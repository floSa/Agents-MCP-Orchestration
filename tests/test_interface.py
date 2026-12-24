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
