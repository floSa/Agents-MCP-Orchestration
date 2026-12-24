"""Règles de l'usine et déroulé complet, avec le cerveau déterministe."""
import asyncio
import tracemalloc

import pytest

from usine import main as module_main
from usine.agent import OutilEnErreur
from usine.cerveau import construire_cerveau
from usine.config import MAX_MACHINES, RECETTES, Config, analyser_commande
from usine.etat import Etat
from usine.orchestration import lancer_commande
from usine.rendu import ligne_evenement, mermaid_sequence


def config(**valeurs) -> Config:
    base = {"provider": "fake", "seed": 1, "stock_initial": {"roue": 3, "batterie": 2, "chassis": 1}}
    return Config(**(base | valeurs))


def test_commande_comprise():
    machines = analyser_commande("2 Motos, 1 voiture et camion.")
    assert [m["id"] for m in machines] == ["moto#1", "moto#2", "voiture#1", "camion#1"]


@pytest.mark.parametrize("texte", [
    "", "0 moto", "3 avions", "1 moto + 1 avion", "2 motos 3 voitures", "-2 motos",
    f"{MAX_MACHINES + 1} motos",
])
def test_commande_refusee(texte):
    with pytest.raises(ValueError):
        asyncio.run(lancer_commande(texte, config()))


def test_commande_enorme_refusee_sans_rien_creer():
    """La borne est vérifiée avant de créer les machines. 100 000 suffit à le prouver sans danger."""
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="trop grande"):
            analyser_commande("100000 motos")
        assert tracemalloc.get_traced_memory()[1] < 1_000_000
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("vehicule", RECETTES)
@pytest.mark.parametrize("graine", range(3))
def test_plus_grande_commande_livree_et_stock_juste(vehicule, graine):
    """Stock vide au départ : chaque pièce livrée est soit consommée, soit encore en stock."""
    sortie = asyncio.run(lancer_commande(
        f"{MAX_MACHINES} {vehicule}s", config(seed=graine, stock_initial={})))
    assert list(sortie["etat"]["suivi"].values()) == ["livrée"] * MAX_MACHINES

    livrees = dict.fromkeys(RECETTES[vehicule], 0)
    for evenement in sortie["trace"].journal:
        if evenement["type"] == "observation" and evenement["nom"] == "fournir_pieces":
            lot = evenement["detail"]["resultat"]
            livrees[lot["piece"]] += lot["quantite"]
    attendu = {p: livrees[p] - n * MAX_MACHINES for p, n in RECETTES[vehicule].items()}
    assert sortie["etat"]["stock"] == attendu
    assert min(attendu.values()) >= 0


def test_fabricant_inutile_si_le_stock_suffit():
    sortie = asyncio.run(lancer_commande("1 moto", config(stock_initial=dict(RECETTES["moto"]))))
    assert {e["agent"] for e in sortie["trace"].journal} == {"Chef d'usine", "Assembleur"}
    assert set(sortie["etat"]["stock"].values()) == {0}


def test_assemblage_refuse_sans_rien_retirer():
    etat = Etat(stock={"roue": 4, "batterie": 0, "chassis": 1})
    with pytest.raises(ValueError, match="Stock insuffisant"):
        etat.consommer(RECETTES["moto"])
    assert etat.stock == {"roue": 4, "batterie": 0, "chassis": 1}


def test_outil_en_erreur_arrete_avec_un_message(monkeypatch):
    def en_panne(self, recette):
        raise RuntimeError("machine-outil bloquée")
    monkeypatch.setattr(Etat, "consommer", en_panne)
    with pytest.raises(OutilEnErreur, match="Assembleur.*assembler_vehicule.*bloquée"):
        asyncio.run(lancer_commande("1 moto", config()))

    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setattr("sys.argv", ["usine", "1 moto"])
    with pytest.raises(SystemExit, match="Production arrêtée.*assembler_vehicule"):
        module_main.main()


def test_cerveau_inconnu_refuse():
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        construire_cerveau(config(provider="opnai"))


def test_la_sortie_du_modele_ne_peut_pas_injecter_de_html():
    ligne = ligne_evenement({"profondeur": 0, "agent": "Chef d'usine", "type": "cerveau",
                             "nom": "", "detail": {"brut": "<img src=x>"}})
    assert "<img" not in ligne


def test_diagramme_trop_grand_raccourci_au_lieu_de_disparaitre():
    """Au-delà de 50 000 caractères, Mermaid remplace tout le diagramme par un message d'erreur."""
    ancien = {"agent": "Fabricant", "type": "garde-fou", "nom": "appeler_fournisseur"}
    recent = {"agent": "Chef d'usine", "type": "outil", "nom": "livrer_commande"}
    source = mermaid_sequence([ancien] * 2000 + [recent])
    assert len(source) < 50_000
    lignes = source.splitlines()
    assert "clôture la commande" in lignes[5]     # le plus récent, en haut, reste
    masques = 2001 - source.count("appeler_fournisseur") - 1
    assert f"{masques} messages plus anciens masqués" in lignes[-1]   # la note, en bas
    assert "masqués" not in mermaid_sequence([ancien, recent])
