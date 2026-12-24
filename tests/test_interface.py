"""Interface Streamlit, jouée sans navigateur (`AppTest`)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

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


def test_le_deroule_reste_apres_un_changement_de_mode(page):
    produire(page, "Graphe animé")
    page.radio[0].set_value("Tableau structuré").run()
    assert [m.label for m in page.metric] == ["Événements", "Stock final", "Machines livrées"]
    assert page.metric[0].value == str(len(page.dataframe[0].value))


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
