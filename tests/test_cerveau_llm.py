"""Garde-fous du cerveau LLM, face à un faux service HTTP local."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from usine import cerveau as module_cerveau
from usine.cerveau import Action, CerveauLLM, ServiceLLMIndisponible, _accord, _extraire_json
from usine.config import Config
from usine.orchestration import lancer_commande
from usine.trace import Trace


@pytest.fixture
def service():
    """Lance un faux service ; `repondre(numero_appel) -> (code HTTP, contenu du modèle)`."""
    serveurs = []

    def lancer(repondre):
        appels = []

        class Gestionnaire(BaseHTTPRequestHandler):
            def do_POST(self):
                appels.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                code, contenu = repondre(len(appels))
                corps = json.dumps({"choices": [{"message": {"content": contenu}}]}).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(corps)))
                    self.end_headers()
                    self.wfile.write(corps)
                except OSError:
                    pass  # client parti : c'est le cas du test de délai dépassé

            def log_message(self, *args):
                pass

        serveur = ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        serveurs.append(serveur)
        return f"http://127.0.0.1:{serveur.server_port}/v1", appels

    yield lancer
    for serveur in serveurs:
        serveur.shutdown()
        serveur.server_close()


def produire(url, commande="1 moto", trace=None, cle="essai"):
    config = Config(provider="llm", llm_base_url=url, llm_api_key=cle, seed=1,
                    stock_initial={"roue": 3, "batterie": 2, "chassis": 0})
    return asyncio.run(lancer_commande(commande, config, trace))


def evenements(trace, type_):
    return [e for e in trace.journal if e["type"] == type_]


@pytest.mark.parametrize("texte, attendu", [
    ('{"action": "terminer"}', {"action": "terminer"}),
    ('Voici : {"action": "terminer"} voilà', {"action": "terminer"}),
    ("", None), ("bla", None), ("{cassé}", None), ("[1, 2]", None), ("42", None), ("null", None),
])
def test_extraire_json(texte, attendu):
    assert _extraire_json(texte) == attendu


@pytest.mark.parametrize("contenu", [
    "n'importe quoi", "[1, 2]", "null", None, '{"action": ["x"], "nom": {}}',
    '{"action": "outil", "nom": "outil_invente"}', '{"action": "terminer"}',
])
def test_modele_qui_deraille_production_correcte(service, contenu):
    """Toujours la même mauvaise réponse : la commande est quand même livrée, corrections tracées."""
    url, _ = service(lambda n: (200, contenu))
    sortie = produire(url)
    assert sortie["etat"]["suivi"] == {"moto#1": "livrée"}
    assert evenements(sortie["trace"], "garde-fou")


@pytest.mark.parametrize("donnees, attendu", [
    ({"action": "terminer"}, True), ({"action": "outil", "nom": "terminer"}, True),
    ({"action": "terminer", "nom": "livrer"}, False), ({"action": "outil", "nom": ""}, False),
])
def test_terminer_reconnu_dans_les_deux_champs(donnees, attendu):
    assert _accord(donnees, Action("terminer"), ["livrer"]) is attendu


def test_bon_choix_accepte_sans_correction(service):
    url, appels = service(lambda n: (200, '{"action": "outil", "nom": "lire_commande"}'))
    trace = produire(url)["trace"]
    types = [e["type"] for e in trace.journal]
    assert types[:4] == ["objectif", "cerveau", "outil", "observation"]
    assert appels[0]["model"] == "chat"


@pytest.mark.parametrize("reflexion, delai", [(False, 60.0), (True, 180.0)])
def test_la_reflexion_a_le_temps_de_repondre(reflexion, delai):
    assert CerveauLLM(Config(llm_thinking=reflexion)).client.timeout.read == delai


def test_la_reflexion_a_la_place_de_finir(service, monkeypatch):
    url, appels = service(lambda n: (200, "bla"))
    produire(url)
    monkeypatch.setenv("LLM_THINKING", "1")
    produire(url)
    assert (appels[0]["max_tokens"], appels[-1]["max_tokens"]) == (512, 2048)
    # La réflexion a son propre budget, sous le plafond : il reste de quoi répondre.
    assert "reasoning_budget_tokens" not in appels[0]
    assert appels[-1]["reasoning_budget_tokens"] < appels[-1]["max_tokens"]


def test_le_chef_sait_si_la_commande_est_deja_close(service):
    """Sans cette information, rien ne distingue « clôturer » de « terminer » pour le modèle."""
    url, appels = service(lambda n: (200, "bla"))
    produire(url)
    situations = [a["messages"][1]["content"] for a in appels if "livrer_commande_fait" in a["messages"][1]["content"]]
    assert '"livrer_commande_fait": false' in situations[0]
    assert '"livrer_commande_fait": true' in situations[-1]


def test_le_fabricant_ne_voit_que_la_piece_courante():
    historique = [
        {"nom": "rechercher_fournisseur", "args": {"piece": "roue"}, "resultat": "ok"},
        {"nom": "appeler_fournisseur", "args": {"piece": "roue"}, "resultat": {"quantite": 2}},
    ]
    contexte = CerveauLLM._ctx_fabricant(None, {"manquants": {"roue": 5, "chassis": 1}}, historique)
    assert contexte == {"piece_courante": "roue", "besoin": 5, "fournisseur_trouve": True,
                        "cumule_recu": 2, "reste_a_recevoir": 3, "pieces_suivantes": ["chassis"]}
    historique += [{"nom": "ajouter_au_stock", "args": {"piece": p}, "resultat": {}} for p in ("roue", "chassis")]
    assert CerveauLLM._ctx_fabricant(None, {"manquants": {"roue": 5, "chassis": 1}}, historique) == {
        "piece_courante": None}


def test_le_chef_voit_le_dernier_retour_de_la_machine_courante(service):
    """Après le Fabricant, le Chef doit lire « en_stock », pas l'ancien « manquants »."""
    url, appels = service(lambda n: (200, "bla"))
    produire(url, "2 motos")
    statuts = []
    for appel in appels:
        situation = appel["messages"][1]["content"]
        if '"dernier_retour"' in situation:
            retour = json.loads(situation[situation.index("{"):situation.rindex("}") + 1])["dernier_retour"]
            statut = retour and retour["statut"]
            if not statuts or statuts[-1] != statut:
                statuts.append(statut)
    assert statuts == [None, "manquants", "en_stock", "livré"] * 2


def test_panne_passagere_ne_perd_pas_la_production(service):
    """Une erreur 500 sur deux : jamais 3 de suite, la production va au bout."""
    url, _ = service(lambda n: (500 if n % 2 else 200, "bla"))
    sortie = produire(url)
    assert sortie["etat"]["suivi"] == {"moto#1": "livrée"}
    assert any("HTTP 500" in e["detail"]["raison"] for e in evenements(sortie["trace"], "garde-fou"))


@pytest.mark.parametrize("code, nb_appels, message", [(500, 3, "3 fois de suite"), (401, 1, "LLM_API_KEY")])
def test_service_en_echec_arrete_la_production(service, code, nb_appels, message):
    url, appels = service(lambda n: (code, ""))
    with pytest.raises(ServiceLLMIndisponible, match=message):
        produire(url)
    assert len(appels) == nb_appels


def test_cle_absente_signalee(service):
    url, _ = service(lambda n: (401, ""))
    with pytest.raises(ServiceLLMIndisponible, match="LLM_API_KEY"):
        produire(url, cle="")


def test_service_trop_lent(service, monkeypatch):
    original = httpx.AsyncClient
    monkeypatch.setattr(module_cerveau.httpx, "AsyncClient", lambda timeout: original(timeout=0.1))
    url, _ = service(lambda n: (time.sleep(0.5), (200, "bla"))[1])
    trace = Trace()
    with pytest.raises(ServiceLLMIndisponible, match="ReadTimeout"):
        produire(url, trace=trace)
    assert len(evenements(trace, "garde-fou")) == 2


def test_service_absent():
    with pytest.raises(ServiceLLMIndisponible, match="injoignable"):
        produire("http://127.0.0.1:9/v1")
