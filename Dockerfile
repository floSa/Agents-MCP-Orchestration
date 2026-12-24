# Image de l'application (interface Streamlit + agents).
# Le LLM est fourni par le service central LLM-Service (voir docker-compose.yml).
FROM python:3.12-slim

WORKDIR /app

# 1) Dépendances, exactement celles de uv.lock (en cache tant que ces deux fichiers ne changent pas)
COPY pyproject.toml uv.lock ./
# uv (version fixée : construction reproductible) est monté le temps de l'installation seulement,
# il ne reste pas dans l'image.
RUN --mount=from=ghcr.io/astral-sh/uv:0.12.17,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-install-project --no-cache
ENV PATH="/app/.venv/bin:$PATH"

# 2) Code de l'application
COPY usine ./usine

RUN useradd --create-home usine
USER usine

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]

# Streamlit accessible depuis l'extérieur du conteneur. « serverAddress » évite qu'au démarrage
# il aille chercher l'adresse publique de la machine pour l'afficher, alors que rien n'y répond.
CMD ["streamlit", "run", "usine/streamlit_app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", \
     "--server.headless=true", "--browser.gatherUsageStats=false", "--browser.serverAddress=localhost"]
