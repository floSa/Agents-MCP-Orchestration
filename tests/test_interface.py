"""Interface Streamlit, jouée sans navigateur (`AppTest`)."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.components import v1 as components
from streamlit.delta_generator import DeltaGenerator
from streamlit.testing.v1 import AppTest

from usine.cerveau import CerveauLLM
from usine.config import Config
from usine.trace import Trace

APPLICATION = str(Path(__file__).resolve().parent.parent / "usine" / "streamlit_app.py")
MODES = ["Graphe animé", "Diagramme de séquence", "Cartes narratives", "Journal narratif",
         "Tableau structuré", "Liste indentée (classique)"]


@pytest.fixture
def page(monkeypatch):
    for nom, valeur in {"LLM_PROVIDER": "fake", "SEED": "1",
                        "STOCK_INITIAL": "roue:3,batterie:2,chassis:1"}.items():
        monkeypatch.setenv(nom, valeur)
    return AppTest.from_file(APPLICATION, default_timeout=30)


def produire(page, mode):
    page.run()
    page.radio[0].set_value(mode)
    page.button[0].click().run()
    assert not page.exception
    return page


@pytest.mark.parametrize("mode", MODES)
def test_rien_de_parasite_a_l_ecran(page, mode):
    """Un « ... » dans le script est affiché par Streamlit : on lisait « Ellipsis » sous le déroulé."""
    assert not [m.value for m in produire(page, mode).markdown if "Ellipsis" in m.value]


def test_diagramme_sans_le_composant_retire_par_streamlit(page, monkeypatch):
    """`components.html` doit disparaître de Streamlit : le diagramme passe par `st.iframe`."""
    monkeypatch.setattr(components, "html", lambda *a, **k: pytest.fail("components.html appelé"))
    assert produire(page, "Diagramme de séquence").get("iframe")


def test_diagramme_leger_en_direct_et_complet_a_la_fin(page, monkeypatch):
    """Tout redessiner avant chaque décision laissait l'iframe blanche sur une grande commande."""
    sources = []
    original = DeltaGenerator.iframe
    monkeypatch.setattr(DeltaGenerator, "iframe",
                        lambda zone, source, **k: (sources.append(source), original(zone, source, **k))[1])

    async def modele(cerveau, messages):
        return "{}"   # toujours corrigé : un dessin avant chaque appel du modèle

    monkeypatch.setattr(CerveauLLM, "_appeler", modele)
    monkeypatch.setenv("LLM_PROVIDER", "llm")
    page.run()
    page.radio[0].set_value("Diagramme de séquence")
    page.text_input[0].set_value("4 camions")
    page.button[0].click().run()
    assert not page.exception

    def messages(source):
        return source.count("->>") + source.count("Note over")

    *en_direct, a_la_fin = sources
    assert len(en_direct) > 50
    assert max(map(messages, en_direct)) <= 41   # 40 messages et la note
    assert messages(a_la_fin) > 200 and "masqués" not in a_la_fin


def test_le_deroule_reste_apres_un_changement_de_mode(page):
    produire(page, "Graphe animé")
    page.radio[0].set_value("Tableau structuré").run()
    assert [m.label for m in page.metric] == ["Événements", "Stock final", "Machines livrées"]
    assert page.metric[0].value == str(len(page.dataframe[0].value))


def test_affichage_a_jour_avant_d_attendre_le_modele():
    """Sinon, les dernières actions ne s'affichent qu'après la réponse du modèle."""
    faits = []
    trace = Trace(on_attente=lambda: faits.append("affichage"))
    agent = SimpleNamespace(nom="Fournisseur", role="", catalogue={}, trace=trace,
                            noms_outils=lambda: ["fournir_pieces"], noms_delegations=lambda: [])
    cerveau = CerveauLLM(Config(llm_api_key="essai"))

    async def modele(messages):
        faits.append("attente")
        return '{"action": "outil", "nom": "fournir_pieces"}'

    cerveau._appeler = modele
    asyncio.run(cerveau.decider(agent, {"piece": "roue"}, [], None))
    assert faits == ["affichage", "attente"]


def test_message_d_arret_au_dessus_du_deroule(page, monkeypatch):
    """Sous un long déroulé, le message était hors de l'écran : rien ne semblait s'être passé."""
    monkeypatch.setenv("LLM_PROVIDER", "llm")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LLM_API_KEY", "essai")
    produire(page, "Journal narratif")
    for _ in range(2):  # à l'arrêt, puis après un changement de mode
        types = [element.type for element in page.main]
        assert "injoignable" in page.error[0].value
        assert types.index("error") < types.index("subheader")
        page.radio[0].set_value("Cartes narratives").run()


@pytest.mark.parametrize("mode", ["Graphe animé", "Diagramme de séquence", "Journal narratif",
                                  "Tableau structuré", "Liste indentée (classique)"])
def test_grande_commande_sans_tout_redessiner_a_chaque_action(page, mode, monkeypatch):
    """Un dessin par action figeait le navigateur plusieurs minutes sur 24 camions."""
    dessins = []
    for nom in ("markdown", "dataframe", "graphviz_chart", "iframe"):
        original = getattr(DeltaGenerator, nom)
        monkeypatch.setattr(DeltaGenerator, nom, lambda *a, _o=original, **k: (dessins.append(1), _o(*a, **k))[1])
    page.run()
    page.radio[0].set_value(mode)
    page.text_input[0].set_value("24 camions")
    dessins.clear()
    page.button[0].click().run()
    assert not page.exception
    assert int(page.metric[0].value) > 1000
    assert len(dessins) < 200
