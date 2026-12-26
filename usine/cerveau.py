"""Le « cerveau » des agents : c'est lui qui décide la prochaine action.

Deux implémentations interchangeables :

- `CerveauFake` : **déterministe**, applique les règles métier sans aucun LLM.
  C'est la référence : elle permet de faire tourner et de comprendre tout l'arbre d'agents
  sans dépendance. C'est ici qu'est encodée la logique de chaque agent.

- `CerveauLLM` : appelle le **service LLM central** (API compatible OpenAI, modèle « chat »)
  et lui demande de choisir l'action (au format JSON). Expérimental — la qualité dépend du modèle et du prompt.

Interface commune : `await cerveau.decider(agent, objectif, historique, etat) -> Action`.

`historique` est la liste des actions déjà faites par CET agent durant CETTE tâche :
chaque entrée vaut `{"type", "nom", "args", "resultat"}`. Le cerveau s'en sert pour savoir
où il en est (les agents « sans mémoire » repartent d'un historique vide à chaque appel).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx


class ServiceLLMIndisponible(RuntimeError):
    """Le service LLM ne répond pas ou refuse les appels : inutile de continuer."""


@dataclass
class Action:
    """Décision du cerveau pour un tour de boucle."""

    type: str                       # "outil" | "deleguer" | "terminer"
    nom: str = ""                   # nom de l'outil ou de la délégation
    args: dict = field(default_factory=dict)
    resultat: Any = None            # rempli uniquement pour "terminer"


# --------------------------------------------------------------------------------------
# Petits utilitaires pour relire l'historique
# --------------------------------------------------------------------------------------
def _fait(historique: list[dict], nom: str) -> bool:
    return any(h["nom"] == nom for h in historique)


def _resultat(historique: list[dict], nom: str):
    for h in historique:
        if h["nom"] == nom:
            return h["resultat"]
    return None


def _filtrer(historique: list[dict], nom: str, **args_egaux) -> list[dict]:
    """Renvoie les entrées d'un nom donné dont les args correspondent."""
    resultat = []
    for h in historique:
        if h["nom"] != nom:
            continue
        if all(h["args"].get(cle) == valeur for cle, valeur in args_egaux.items()):
            resultat.append(h)
    return resultat


# ======================================================================================
# Cerveau déterministe (référence)
# ======================================================================================
class CerveauFake:
    """Encode la politique de chaque agent. Aucune dépendance, 100 % reproductible."""

    async def fermer(self) -> None:
        """Rien à libérer (même interface que `CerveauLLM`)."""

    async def decider(self, agent, objectif, historique, etat) -> Action:
        nom = agent.nom
        if nom.startswith("Chef"):
            return self._chef(objectif, historique, etat)
        if nom == "Assembleur":
            return self._assembleur(objectif, historique, etat)
        if nom == "Fabricant":
            return self._fabricant(objectif, historique, etat)
        if nom == "Fournisseur":
            return self._fournisseur(objectif, historique, etat)
        raise ValueError(f"Aucune politique pour l'agent '{nom}'")

    # --- Chef d'usine (orchestrateur) ----------------------------------------
    def _chef(self, objectif, historique, etat) -> Action:
        commande = objectif["commande"]

        # 1) Lire la commande pour obtenir le plan (liste de machines).
        if not _fait(historique, "lire_commande"):
            return Action("outil", "lire_commande", {"commande": commande})
        plan = _resultat(historique, "lire_commande") or []

        # 2) Trouver la première machine pas encore livrée (le suivi est dans l'état partagé).
        courante = next((m for m in plan if etat.suivi.get(m["id"]) != "livrée"), None)

        # 3) Tout est livré → clôturer la commande.
        if courante is None:
            if not _fait(historique, "livrer_commande"):
                return Action("outil", "livrer_commande", {"machines": [m["id"] for m in plan]})
            return Action("terminer", resultat={
                "statut": "commande_livrée",
                "machines": [m["id"] for m in plan],
            })

        machine_id, vehicule = courante["id"], courante["vehicule"]
        assemblages = _filtrer(historique, "appeler_assembleur", machine_id=machine_id)
        fabrications = _filtrer(historique, "appeler_fabricant", machine_id=machine_id)

        # 4) Pas encore tenté d'assembler cette machine → déléguer à l'Assembleur.
        if not assemblages:
            return Action("deleguer", "appeler_assembleur", {"machine_id": machine_id, "vehicule": vehicule})

        dernier = assemblages[-1]["resultat"] or {}

        # 5a) L'Assembleur a livré → marquer la machine comme livrée (suivi).
        if dernier.get("statut") == "livré":
            return Action("outil", "suivi_commande", {"machine_id": machine_id, "statut": "livrée"})

        # 5b) Il manque des pièces.
        if not fabrications:
            # On n'a pas encore fabriqué → déléguer au Fabricant les pièces manquantes.
            return Action("deleguer", "appeler_fabricant", {
                "machine_id": machine_id,
                "manquants": dernier.get("manquants", {}),
            })
        # Pièces fabriquées → on relance l'Assembleur (cette fois le stock suffit).
        return Action("deleguer", "appeler_assembleur", {"machine_id": machine_id, "vehicule": vehicule})

    # --- Assembleur (sans mémoire) -------------------------------------------
    def _assembleur(self, objectif, historique, etat) -> Action:
        vehicule = objectif["vehicule"]

        if not _fait(historique, "lire_recette"):
            return Action("outil", "lire_recette", {"vehicule": vehicule})
        if not _fait(historique, "interroger_stock"):
            return Action("outil", "interroger_stock", {})

        recette = _resultat(historique, "lire_recette") or {}
        stock = _resultat(historique, "interroger_stock") or {}

        # Déficit = besoin − stock, pièce par pièce.
        manquants = {
            piece: besoin - stock.get(piece, 0)
            for piece, besoin in recette.items()
            if besoin > stock.get(piece, 0)
        }
        if manquants:
            # Il manque des pièces : on remonte la liste au Chef (sans appeler le Fabricant).
            return Action("terminer", resultat={
                "statut": "manquants", "vehicule": vehicule, "manquants": manquants,
            })

        # Tout est là : on assemble (consomme le stock) puis on livre.
        if not _fait(historique, "assembler_vehicule"):
            return Action("outil", "assembler_vehicule", {"vehicule": vehicule})
        if not _fait(historique, "livrer_vehicule"):
            return Action("outil", "livrer_vehicule", {"vehicule": vehicule})
        return Action("terminer", resultat={"statut": "livré", "vehicule": vehicule})

    # --- Fabricant (boucle, mémoire de boucle) -------------------------------
    def _fabricant(self, objectif, historique, etat) -> Action:
        manquants = objectif["manquants"]  # {piece: deficit}

        for piece, deficit in manquants.items():
            deja_ajoute = _filtrer(historique, "ajouter_au_stock", piece=piece)
            if deja_ajoute:
                continue  # cette pièce est terminée

            cherche = _filtrer(historique, "rechercher_fournisseur", piece=piece)
            livraisons = _filtrer(historique, "appeler_fournisseur", piece=piece)
            cumule = sum((h["resultat"] or {}).get("quantite", 0) for h in livraisons)

            if not cherche:
                return Action("outil", "rechercher_fournisseur", {"piece": piece})
            if cumule < deficit:
                # Pas encore assez reçu → on (re)commande au Fournisseur.
                return Action("deleguer", "appeler_fournisseur", {"piece": piece})
            # Assez reçu → on verse au stock la quantité cumulée.
            return Action("outil", "ajouter_au_stock", {"piece": piece, "quantite": cumule})

        # Toutes les pièces manquantes ont été produites et versées au stock.
        return Action("terminer", resultat={"statut": "en_stock", "produites": manquants})

    # --- Fournisseur (sans mémoire) ------------------------------------------
    def _fournisseur(self, objectif, historique, etat) -> Action:
        piece = objectif["piece"]
        if not _fait(historique, "fournir_pieces"):
            return Action("outil", "fournir_pieces", {"piece": piece})
        recu = _resultat(historique, "fournir_pieces") or {}
        return Action("terminer", resultat={"piece": piece, "quantite": recu.get("quantite", 0)})


# ======================================================================================
# Cerveau LLM (service LLM central, modèle « chat »)
# ======================================================================================
#
# Pourquoi un garde-fou déterministe ?
# ------------------------------------
# Un petit modèle local (4B) ne tient pas une boucle « ReAct » brute : observé en vrai sur
# « 1 moto », il répète 40 fois la même lecture, corrompt un nom d'outil
# (« appeler_fabri fabricant ») ou invente des pièces manquantes. On garde donc le LLM AU
# VOLANT — c'est lui qui choisit la prochaine action à chaque tour — mais on l'encadre :
#
#   1. prompt par agent (rôle + règles + liste EXACTE des actions + exemples ciblés) ;
#   2. situation DIGÉRÉE (arithmétique pré-calculée : déficit, cumul reçu, machine courante)
#      plutôt qu'un historique brut illisible — et contexte volontairement court ;
#   3. le modèle ne choisit QUE l'action et son nom ; les arguments (sommes, dictionnaires,
#      identifiants) sont fournis par la référence déterministe — un 4B ne les calcule pas ;
#   4. validation contre `CerveauFake` (la référence) : si le modèle dérape (nom inconnu,
#      répétition, mauvais aiguillage, arrêt prématuré), on RELANCE avec un indice, puis on
#      CORRIGE/FORCE l'action de référence — c'est le « corriger/forcer » attendu ;
#   5. une panne passagère du service (délai dépassé, erreur 5xx, réponse mal formée) force aussi
#      l'action de référence ; un service absent, un refus (clé, modèle) ou 3 pannes de suite
#      arrêtent la production avec un message clair ;
#   6. la sortie BRUTE du modèle et chaque correction sont tracées (journal) pour le débogage.
#
# Conséquence : le déroulé reste celui du cerveau fake (donc le MÊME résultat final), mais on
# voit dans le journal ce que le modèle propose réellement à chaque étape et où il faut le
# corriger. C'est précisément l'objet pédagogique : observer un petit modèle piloter, et le
# fiabiliser.
#
# (Alternative envisagée : l'API tool-calling native de l'API OpenAI. Elle fiabilise le FORMAT
#  des appels mais pas la LOGIQUE — répétitions, aiguillage, arrêt — qui sont ici le vrai
#  problème. On garde donc le protocole JSON maison, plus lisible pour le tutoriel.)


# --- Règles, par agent, injectées dans le prompt système. -----------------------------
_REGLES = {
    "chef": (
        "Déroulé attendu :\n"
        "- 'lire_commande_fait' est faux : lire_commande.\n"
        "- Tant que 'machines_restantes' > 0, regarde le statut de 'dernier_retour' pour la machine courante :\n"
        "  - null (pas commencée) : appeler_assembleur.\n"
        "  - 'manquants' : appeler_fabricant.\n"
        "  - 'en_stock' (pièces produites) : appeler_assembleur.\n"
        "  - 'livré' (machine finie, pas encore enregistrée) : suivi_commande.\n"
        "- Quand 'machines_restantes' = 0 : livrer_commande si 'livrer_commande_fait' est"
        " faux, termine s'il est vrai."
    ),
    "assembleur": (
        "Déroulé attendu :\n"
        "1. lire_recette du véhicule.\n"
        "2. interroger_stock.\n"
        "3. Regarde le champ 'manque' de la situation : s'il liste des pièces"
        " (besoin > stock), termine (l'usine fera produire ces pièces).\n"
        "4. Si 'manque' vaut {} (rien ne manque), assembler_vehicule puis livrer_vehicule,"
        " puis termine.\n"
        "('manque' = null signifie : pas encore calculé, continue les lectures.)"
    ),
    "fabricant": (
        "Déroulé attendu, pièce par pièce, pour 'piece_courante' :\n"
        "1. Si 'fournisseur_trouve' est faux : rechercher_fournisseur.\n"
        "2. Si 'fournisseur_trouve' est vrai et 'reste_a_recevoir' > 0 : appeler_fournisseur"
        " (autant de fois qu'il le faut).\n"
        "3. Si 'fournisseur_trouve' est vrai et 'reste_a_recevoir' = 0 : ajouter_au_stock.\n"
        "4. Quand toutes les pièces sont versées (piece_courante = null), termine."
    ),
    "fournisseur": (
        "Déroulé attendu : appelle fournir_pieces une seule fois, puis termine."
    ),
}

# --- Exemples ciblés (few-shot), par agent. -------------------------------------------
_EXEMPLES = {
    "chef": (
        'Exemples : {"action": "outil", "nom": "lire_commande"} ; '
        '{"action": "deleguer", "nom": "appeler_assembleur"} ; '
        '{"action": "deleguer", "nom": "appeler_fabricant"} ; '
        '{"action": "outil", "nom": "suivi_commande"} ; {"action": "terminer"}'
    ),
    "assembleur": (
        'Exemples : {"action": "outil", "nom": "lire_recette"} ; '
        '{"action": "outil", "nom": "interroger_stock"} ; '
        '{"action": "outil", "nom": "assembler_vehicule"} ; {"action": "terminer"}'
    ),
    "fabricant": (
        'Exemples : {"action": "outil", "nom": "rechercher_fournisseur"} ; '
        '{"action": "deleguer", "nom": "appeler_fournisseur"} ; '
        '{"action": "outil", "nom": "ajouter_au_stock"} ; {"action": "terminer"}'
    ),
    "fournisseur": (
        'Exemples : {"action": "outil", "nom": "fournir_pieces"} ; {"action": "terminer"}'
    ),
}


class _PannePassagere(Exception):
    """Échec d'un appel qui peut réussir au suivant."""


class CerveauLLM:
    """Pilote les agents avec le modèle « chat » du service LLM central, encadré par une référence déterministe.

    Le modèle choisit la prochaine action ; `CerveauFake` valide et, en cas de dérapage,
    corrige/force. Voir l'explication détaillée en tête de section.
    """

    def __init__(self, config):
        self.config = config
        # La réflexion dure : à 60 s, un « 1 moto + 1 voiture » s'arrêtait sur 3 délais dépassés.
        self.client = httpx.AsyncClient(timeout=180.0 if config.llm_thinking else 60.0)
        self.oracle = CerveauFake()      # référence : valide et corrige les choix du modèle
        self.max_relances = 2            # relances guidées avant de forcer l'action de référence
        self.max_pannes = 3              # pannes de suite du service avant d'arrêter la production
        self.pannes = 0

    async def fermer(self) -> None:
        await self.client.aclose()

    # --- prompt système, taillé pour l'agent courant -------------------------
    def _cle_agent(self, agent) -> str:
        nom = agent.nom
        if nom.startswith("Chef"):
            return "chef"
        if nom == "Assembleur":
            return "assembleur"
        if nom == "Fabricant":
            return "fabricant"
        if nom == "Fournisseur":
            return "fournisseur"
        return "chef"

    def _actions_agent(self, agent) -> str:
        """Liste EXACTE des actions de cet agent (et d'elles seules)."""
        lignes = []
        for nom in agent.noms_outils():
            lignes.append(f'- {{"action": "outil", "nom": "{nom}"}} : {agent.catalogue.get(nom, "")}')
        for nom in agent.noms_delegations():
            lignes.append(f'- {{"action": "deleguer", "nom": "{nom}"}} : {agent.catalogue.get(nom, "")}')
        lignes.append('- {"action": "terminer"} : la tâche de cet agent est finie.')
        return "\n".join(lignes)

    def _prompt_systeme(self, agent) -> str:
        cle = self._cle_agent(agent)
        return (
            f"Tu es l'agent « {agent.nom} ». {agent.role}\n\n"
            f"{_REGLES[cle]}\n\n"
            "Actions possibles (n'en choisis AUCUNE autre) :\n"
            f"{self._actions_agent(agent)}\n\n"
            "Tu choisis UNE seule action à la fois, selon la situation fournie.\n"
            'Réponds STRICTEMENT par un objet JSON : {"action": "outil|deleguer|terminer",'
            ' "nom": "<nom exact>"}.\n'
            "Les ARGUMENTS sont calculés automatiquement : ne fournis QUE \"action\" et \"nom\".\n"
            "Ne répète jamais une étape déjà faite. Quand il n'y a plus rien à faire, réponds"
            ' {"action": "terminer"}.\n'
            f"{_EXEMPLES[cle]}"
        )

    # --- situation digérée, taillée pour l'agent courant ---------------------
    def _contexte_digere(self, agent, objectif, historique, etat) -> dict:
        cle = self._cle_agent(agent)
        if cle == "chef":
            return self._ctx_chef(objectif, historique, etat)
        if cle == "assembleur":
            return self._ctx_assembleur(objectif, historique)
        if cle == "fabricant":
            return self._ctx_fabricant(objectif, historique)
        return self._ctx_fournisseur(objectif, historique)

    def _ctx_chef(self, objectif, historique, etat) -> dict:
        """Seulement les faits utiles maintenant : la liste des 24 machines embrouille le modèle."""
        plan = _resultat(historique, "lire_commande") or []
        restantes = [m for m in plan if etat.suivi.get(m["id"]) != "livrée"]
        if not plan:
            return {"commande": objectif.get("commande"), "lire_commande_fait": False}
        if not restantes:
            return {
                "lire_commande_fait": True,
                "machines_restantes": 0,
                "livrer_commande_fait": _fait(historique, "livrer_commande"),
            }
        courante = restantes[0]["id"]
        retours = [h["resultat"] for h in historique
                   if h["type"] == "deleguer" and h["args"]["machine_id"] == courante]
        return {
            "lire_commande_fait": True,
            "machines_restantes": len(restantes),
            "machine_courante": courante,
            "dernier_retour": retours[-1] if retours else None,
        }

    def _ctx_assembleur(self, objectif, historique) -> dict:
        vehicule = objectif["vehicule"]
        recette = _resultat(historique, "lire_recette")
        stock = _resultat(historique, "interroger_stock")
        manque = None
        if recette and stock is not None:
            manque = {
                piece: besoin - stock.get(piece, 0)
                for piece, besoin in recette.items()
                if besoin > stock.get(piece, 0)
            }
        return {
            "vehicule": vehicule,
            "recette": recette,
            "stock": stock,
            "manque": manque,
            "etapes_faites": [h["nom"] for h in historique],
        }

    def _ctx_fabricant(self, objectif, historique) -> dict:
        """Seulement la pièce courante : l'état des autres pièces embrouille le modèle."""
        restantes = [p for p in objectif["manquants"] if not _filtrer(historique, "ajouter_au_stock", piece=p)]
        if not restantes:
            return {"piece_courante": None}
        piece = restantes[0]
        besoin = objectif["manquants"][piece]
        livraisons = _filtrer(historique, "appeler_fournisseur", piece=piece)
        recu = sum((h["resultat"] or {}).get("quantite", 0) for h in livraisons)
        return {
            "piece_courante": piece,
            "besoin": besoin,
            "fournisseur_trouve": bool(_filtrer(historique, "rechercher_fournisseur", piece=piece)),
            "cumule_recu": recu,
            "reste_a_recevoir": max(0, besoin - recu),
            "pieces_suivantes": restantes[1:],
        }

    def _ctx_fournisseur(self, objectif, historique) -> dict:
        return {
            "piece": objectif["piece"],
            "fournir_pieces_fait": _fait(historique, "fournir_pieces"),
        }

    # --- boucle de décision : proposer (LLM) → valider/corriger (référence) ---
    async def decider(self, agent, objectif, historique, etat) -> Action:
        # Action de référence (déterministe) : sert à valider, à corriger, et à fournir les args.
        action_ref = await self.oracle.decider(agent, objectif, historique, etat)
        profondeur = getattr(agent, "profondeur", 0)

        messages = [
            {"role": "system", "content": self._prompt_systeme(agent)},
            {"role": "user", "content":
                "Situation actuelle :\n"
                + json.dumps(self._contexte_digere(agent, objectif, historique, etat),
                             ensure_ascii=False, indent=2)
                + "\n\nQuelle est la prochaine action ?"},
        ]

        noms_valides = agent.noms_outils() + agent.noms_delegations()
        raison = "réponse illisible"
        for tentative in range(1 + self.max_relances):
            agent.trace.attendre()
            try:
                brut = await self._appeler(messages)
            except _PannePassagere as panne:
                raison = str(panne)
                break  # relancer tout de suite n'aide pas : on force l'action de référence
            # Trace de la sortie BRUTE du modèle (débogage).
            agent.trace.log(profondeur, agent.nom, "cerveau", "",
                            {"tentative": tentative + 1, "brut": brut})
            donnees = _extraire_json(brut)
            if donnees is None:
                raison = "JSON illisible"
            elif _accord(donnees, action_ref, noms_valides):
                return action_ref  # le modèle a choisi la bonne action ; args fournis par la référence
            else:
                raison = (f"proposé action={donnees.get('action')!r} nom={donnees.get('nom')!r}, "
                          f"attendu action={action_ref.type!r} nom={action_ref.nom!r}")
            messages.append({"role": "user", "content": _indice_correctif(agent, historique)})

        # Garde-fou : le modèle a dérapé malgré les relances, ou le service a flanché → on force l'action de référence.
        agent.trace.log(profondeur, agent.nom, "garde-fou", action_ref.nom or action_ref.type,
                        {"raison": raison})
        return action_ref

    async def _appeler(self, messages) -> str:
        """Appelle le service. Lève `_PannePassagere`, ou `ServiceLLMIndisponible` si c'est définitif."""
        try:
            contenu = await self._requete(messages)
        except (httpx.ConnectError, httpx.UnsupportedProtocol, httpx.InvalidURL) as erreur:
            raise ServiceLLMIndisponible(
                f"Service LLM injoignable sur {self.config.llm_base_url}. Démarrer le serveur de modèle, "
                "ou mettre LLM_PROVIDER=fake pour tourner sans modèle."
            ) from erreur
        except (httpx.HTTPError, ValueError, LookupError, TypeError, AttributeError) as erreur:
            code = erreur.response.status_code if isinstance(erreur, httpx.HTTPStatusError) else None
            if code and code < 500 and code not in (408, 429):
                raise ServiceLLMIndisponible(
                    f"Le service LLM refuse la requête (HTTP {code}). "
                    "Vérifier LLM_API_KEY, LLM_MODEL et LLM_BASE_URL."
                ) from erreur
            self.pannes += 1
            panne = f"HTTP {code}" if code else type(erreur).__name__
            if self.pannes >= self.max_pannes:
                raise ServiceLLMIndisponible(
                    f"Le service LLM a échoué {self.pannes} fois de suite ({panne})."
                ) from erreur
            raise _PannePassagere(f"panne du service LLM : {panne}") from erreur
        self.pannes = 0
        return contenu

    async def _requete(self, messages) -> str:
        cle = self.config.llm_api_key   # sans clé, pas d'en-tête : « Bearer » seul est invalide en HTTP
        # La réflexion compte dans max_tokens : sans budget à elle, elle remplit le plafond et la
        # réponse arrive vide. À bout de budget, le serveur la clôt et le modèle répond.
        reflexion = {"max_tokens": 2048, "reasoning_budget_tokens": 1024}
        reponse = await self.client.post(
            f"{self.config.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {cle}"} if cle else {},
            json={
                "model": self.config.llm_model,
                "messages": messages,
                "temperature": 0,
                **(reflexion if self.config.llm_thinking else {"max_tokens": 512}),
                "response_format": {"type": "json_object"},
                # Qwen3.5 réfléchit par défaut : inutile (et lent) pour choisir une action.
                "chat_template_kwargs": {"enable_thinking": self.config.llm_thinking},
            },
        )
        reponse.raise_for_status()
        return reponse.json()["choices"][0]["message"].get("content") or ""


def _extraire_json(texte: str) -> dict | None:
    """Décode un OBJET JSON (pas une liste ni un nombre), en tolérant du texte autour."""
    debut, fin = texte.find("{"), texte.rfind("}")
    try:
        return json.loads(texte[debut:fin + 1]) if 0 <= debut < fin else None
    except ValueError:
        return None


def _accord(donnees: dict, action_ref: Action, noms_valides: list[str]) -> bool:
    """Le choix du modèle correspond-il à l'action de référence ?

    On ne compare que l'action visée (les arguments sont fournis par la référence). On
    tolère une étourderie fréquente du petit modèle : mettre le nom de l'outil dans le
    champ « action » (ex. {"action": "suivi_commande", "nom": "suivi_commande"}). On
    récupère donc son intention en cherchant un nom d'action valide dans les deux champs.
    Pour « terminer », il faut que le modèle dise « terminer », dans l'un ou l'autre champ,
    sans viser d'outil : {"action": "outil", "nom": "terminer"} est fréquent en vrai.
    """
    action = str(donnees.get("action") or "").strip()
    nom = str(donnees.get("nom") or "").strip()
    intention = nom if nom in noms_valides else (action if action in noms_valides else None)
    if action_ref.type == "terminer":
        return intention is None and "terminer" in (action.lower(), nom.lower())
    return intention == action_ref.nom


def _indice_correctif(agent, historique: list[dict]) -> str:
    """Message de relance : rappelle l'état sans révéler la réponse attendue."""
    faites = [h["nom"] for h in historique] or ["aucune"]
    noms = agent.noms_outils() + agent.noms_delegations()
    return (
        "Ta réponse ne convient pas. "
        f"Étapes déjà faites : {faites}. "
        f"Actions valides : {noms}. "
        "Choisis la PROCHAINE action utile non encore faite (ou termine si tout est fait). "
        'Réponds uniquement par le JSON {"action": ..., "nom": ...}.'
    )


def construire_cerveau(config):
    """Fabrique le cerveau selon la configuration (`LLM_PROVIDER`)."""
    if config.provider == "llm":
        return CerveauLLM(config)
    if config.provider == "fake":
        return CerveauFake()
    raise ValueError(f"LLM_PROVIDER={config.provider!r} inconnu : mettre « fake » ou « llm ».")
