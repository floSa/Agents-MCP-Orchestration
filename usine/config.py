"""Configuration et données de référence.

- Les **recettes** (nomenclatures) : combien de pièces par type de machine.
- La **configuration** lue depuis l'environnement (.env) : choix du cerveau (fake/llm),
  accès au service LLM central (API compatible OpenAI), stock initial, graine aléatoire.
- Un petit analyseur de commande texte → liste de machines à produire.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Charge le .env à la racine du projet, quel que soit le répertoire courant de lancement.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# --------------------------------------------------------------------------------------
# Recettes : pour chaque type de machine, le nombre de pièces nécessaires.
# C'est la "nomenclature" de l'usine.
# --------------------------------------------------------------------------------------
RECETTES: dict[str, dict[str, int]] = {
    "moto":    {"roue": 2, "batterie": 1, "chassis": 1},
    "voiture": {"roue": 4, "batterie": 3, "chassis": 2},
    "camion":  {"roue": 4, "batterie": 8, "chassis": 4},
}

# Taille maximale d'une commande. Une machine demande au Chef jusqu'à 4 tours de boucle, plus 3
# pour lire, clôturer et terminer : 24 machines tiennent toujours dans les 100 tours d'un agent.
MAX_MACHINES = 24

# Pour comprendre "2 motos" → type "moto".
_SINGULIER = {
    "motos": "moto", "moto": "moto",
    "voitures": "voiture", "voiture": "voiture",
    "camions": "camion", "camion": "camion",
}


@dataclass
class Config:
    """Configuration de l'exécution, alimentée par l'environnement."""

    # "fake" (déterministe, sans LLM) ou "llm" (service LLM central). "ollama" = ancien alias de "llm".
    provider: str = field(default_factory=lambda: _parser_provider(os.getenv("LLM_PROVIDER", "fake")))
    # API compatible OpenAI du service central : depuis l'hôte http://127.0.0.1:8080/v1,
    # depuis un conteneur du réseau llm-net http://llm-central:8080/v1.
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL") or "http://127.0.0.1:8080/v1")
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL") or "chat")
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    # Réflexion (Qwen3.5) : coupée par défaut, le cerveau ne fait que choisir une action.
    llm_thinking: bool = field(default_factory=lambda: os.getenv("LLM_THINKING", "").strip().lower() in {"1", "true", "oui", "yes"})
    stock_initial: dict[str, int] = field(
        default_factory=lambda: _parser_stock(os.getenv("STOCK_INITIAL", "roue:3,batterie:2,chassis:1"))
    )
    seed: int | None = field(default_factory=lambda: _parser_seed(os.getenv("SEED", "")))


def _parser_provider(texte: str) -> str:
    texte = (texte or "fake").strip().lower()
    return "llm" if texte == "ollama" else texte


def _parser_stock(texte: str) -> dict[str, int]:
    """'roue:3,batterie:2' → {'roue': 3, 'batterie': 2}."""
    stock: dict[str, int] = {}
    for morceau in texte.split(","):
        morceau = morceau.strip()
        if not morceau or ":" not in morceau:
            continue
        piece, quantite = morceau.split(":", 1)
        try:
            stock[piece.strip()] = int(quantite)
        except ValueError:
            continue
    return stock


def _parser_seed(texte: str) -> int | None:
    texte = (texte or "").strip()
    return int(texte) if texte.isdigit() else None


def analyser_commande(texte: str) -> list[dict]:
    """Transforme un texte de commande en liste de machines à produire.

    Exemple : "2 motos + 2 voitures" → [
        {"id": "moto#1", "vehicule": "moto"},
        {"id": "moto#2", "vehicule": "moto"},
        {"id": "voiture#1", "vehicule": "voiture"},
        {"id": "voiture#2", "vehicule": "voiture"},
    ]

    Lève `ValueError` si un morceau n'est pas compris, si la commande est vide ou trop grande :
    sinon l'usine annoncerait « commande livrée » sans avoir tout produit.
    """
    machines: list[dict] = []
    compteurs: dict[str, int] = {}

    # On découpe sur les séparateurs courants : + , et "et".
    for morceau in re.split(r"[+,]|\bet\b", texte.lower()):
        morceau = morceau.strip(" \t\n.")
        if not morceau:
            continue
        # "2 motos" → quantité 2, mot "motos"
        correspondance = re.fullmatch(r"(\d+)?\s*([a-z]+)", morceau)
        type_machine = _SINGULIER.get(correspondance.group(2)) if correspondance else None
        if type_machine is None:
            raise ValueError(
                f"Commande non comprise : « {morceau} ». Machines possibles : {', '.join(RECETTES)}. "
                "Exemple : 2 motos + 1 voiture."
            )
        quantite = int(correspondance.group(1) or "1")
        if len(machines) + quantite > MAX_MACHINES:
            raise ValueError(f"Commande trop grande : {MAX_MACHINES} machines au maximum.")
        for _ in range(quantite):
            compteurs[type_machine] = compteurs.get(type_machine, 0) + 1
            machines.append({
                "id": f"{type_machine}#{compteurs[type_machine]}",
                "vehicule": type_machine,
            })
    if not machines:
        raise ValueError("Commande vide. Exemple : 2 motos + 1 voiture.")
    return machines
