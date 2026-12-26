# MCP-Orchestration — Usine d'agents

**Ce projet montre comment quatre agents se repartissent une commande : un orchestrateur delegue a
des sous-agents, jusqu'a deux niveaux de profondeur, qui agissent sur un stock partage avec des
outils MCP, et chaque action se suit a l'ecran.** Il tourne sans aucun modele (mode `fake`) ou avec
un serveur de modele.

<p align="center">
  <img src="docs/arbre-agents.png" width="390"
       alt="Interface pendant la commande 2 motos + 2 voitures : le Fournisseur est actif, sous le Fabricant et le Chef d'usine ; l'Assembleur a deja travaille">
  <br>
  <em>Capture de l'interface en mode <code>fake</code>, pendant la commande (ralentie pour la prise de vue).</em>
</p>

Tutoriel d'orchestration multi-agents + MCP sur un fil rouge concret : une usine qui fabrique
des machines a la commande. On y voit, sur un seul exemple, les cas de figure de l'orchestration :
orchestrateur, sous-agents, boucles, reutilisation d'agents, profondeur (un agent qui appelle un
agent), etat partage, et outils exposes via MCP (FastMCP).

A lire d'abord : [`docs/architecture.md`](docs/architecture.md) (avec le schema). C'est la
specification complete.

---

## Ce que ca fait

On passe une commande (ex. `2 motos + 2 voitures`). Le Chef d'usine (orchestrateur) :

1. demande a l'Assembleur d'assembler chaque machine ;
2. si des pieces manquent, demande au Fabricant de les produire ;
3. le Fabricant commande au Fournisseur (qui livre 1 a 5 pieces au hasard), et recommande
   jusqu'a obtenir la quantite voulue, puis met le stock a jour ;
4. le Chef relance l'Assembleur, qui assemble et livre.

Chaque action (quel agent, quel outil, quels arguments, quel resultat, a quelle profondeur) est
journalisee et affichee dans une interface Streamlit pour se balader dans l'arbre d'agents.

---

## Arborescence

```
Agents-MCP-Orchestration/
├── README.md
├── docs/
│   ├── architecture.md        <- LA spec (agents, MCP, outils, flux, regles)
│   ├── arbre-agents.png       <- la capture en tete de ce README
│   └── schema_architecture.svg
├── usine/                     <- le package Python
│   ├── config.py              <- recettes + configuration LLM
│   ├── etat.py                <- etat partage : stock + suivi_commande
│   ├── trace.py               <- journal d'evenements (pour Streamlit)
│   ├── cerveau.py             <- le "cerveau" : mode fake (deterministe) ou llm (serveur de modele)
│   ├── agent.py               <- classe Agent + boucle ReAct generique
│   ├── mcp_servers.py         <- les MCP (FastMCP) : atelier, fabrication, fournisseur
│   ├── orchestration.py       <- assemble les agents et lance une commande
│   ├── main.py                <- lancement en ligne de commande
│   ├── rendu.py               <- mise en forme du journal (les modes d'affichage)
│   └── streamlit_app.py       <- interface de suivi
├── tests/                     <- regles de l'usine, cerveau LLM et interface (pytest)
├── pyproject.toml             <- dependances (uv)
├── Dockerfile
├── docker-compose.yml         <- l'app Streamlit (mode fake ou serveur de modele)
└── .env.example               <- variables de configuration
```

---

## Lancer en local (sans Docker)

Prerequis : [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/floSa/Agents-MCP-Orchestration.git
cd Agents-MCP-Orchestration
uv sync                       # cree l'env et installe les dependances

# 1) Demo en ligne de commande, SANS LLM (cerveau deterministe) :
uv run python -m usine.main "2 motos + 2 voitures"

# 2) Interface de suivi :
uv run streamlit run usine/streamlit_app.py
```

L'interface propose six modes d'affichage (barre laterale) : graphe anime, diagramme de sequence,
cartes, journal, tableau et liste indentee. Le deroule se suit en direct et reste a l'ecran : changer
de mode le rejoue autrement, sans relancer. Toucher a la page pendant la production l'interrompt.

Le diagramme de sequence se lit de bas en haut et demande un acces internet (Mermaid est charge
depuis jsdelivr). Pendant la production, il ne montre que les 40 derniers messages ; il s'affiche en
entier a la fin (les plus anciens masques s'il depasse la limite de Mermaid).

Par defaut, `LLM_PROVIDER=fake` : tout tourne sans modele — pratique pour explorer l'architecture.
Seules les quantites livrees par le Fournisseur changent d'un lancement a l'autre ; fixer `SEED`
pour les rejouer a l'identique. `STOCK_INITIAL` regle le stock de depart (voir `.env.example`).
Une commande accepte 24 machines au plus (motos, voitures, camions) ; une commande mal comprise est
refusee, avec un message.

Pour brancher le cerveau sur un vrai modele, il faut un serveur compatible OpenAI (llama.cpp,
LiteLLM, vLLM, Ollama...). Ce depot n'en fournit pas et ne telecharge aucun modele.

```bash
cp .env.example .env     # puis LLM_PROVIDER=llm, LLM_BASE_URL, LLM_MODEL, LLM_API_KEY
uv run python -m usine.main "2 motos + 2 voitures"
```

`LLM_PROVIDER` doit valoir `llm` pour appeler le vrai modele (avec `fake`, la cle n'est pas
utilisee). Par defaut : `http://127.0.0.1:8080/v1`, modele `chat`.

Essai du 24/12/2026, meme modele (Qwen3.5-4B) : 5 commandes, 21 machines, toutes livrees avec un stock
juste. Le modele choisit seul la bonne action 482 fois sur 489 ; le reste est rattrape par les
garde-fous. Compter environ 0,4 s par decision, soit 10 s pour une voiture et 30 s pour
`2 motos + 2 voitures`.

Pour verifier le serveur : `curl -H "Authorization: Bearer <cle>" http://127.0.0.1:8080/v1/models`
doit lister `chat`. La cle reste dans le `.env` local, jamais dans git. La reflexion du modele est coupee par requete
(`LLM_THINKING=1` pour l'activer : tres lent, de 5 a 50 s par decision, soit plusieurs minutes pour
une seule moto ; la reflexion est limitee a 1 024 jetons par decision). Contexte : 16 384 jetons par requete.

---

## Lancer avec Docker

```bash
docker network create llm-net   # une fois ; sans effet s'il existe deja (message d'erreur a ignorer)
docker compose up --build
```

- `app` : l'interface Streamlit, exposee sur http://localhost:8501. Elle rejoint le reseau externe
  `llm-net` et, en mode `llm`, appelle `http://llm-central:8080/v1`.
- Prerequis : le reseau `llm-net` existe, meme en mode `fake`. En mode `llm` : votre serveur de
  modele sur ce reseau sous le nom `llm-central` (ou changer `LLM_BASE_URL` dans
  `docker-compose.yml`), et `LLM_API_KEY` renseignee dans le `.env`.
- Image : Python 3.12, dependances exactes de `uv.lock`, utilisateur non root, controle de sante.
  Port ouvert sur cette machine seulement (l'app n'a pas de mot de passe).
- L'ancien service `ollama` embarque a ete retire du compose (reste dans l'historique git).

---

## Modes du "cerveau"

| `LLM_PROVIDER` | Effet |
|---|---|
| `fake` (defaut) | Cerveau deterministe qui applique les regles, sans modele ni service — pratique pour comprendre et tester l'arbre d'agents. |
| `llm` | Les agents decident via le modele de votre serveur (`ollama` accepte comme ancien alias). |

En mode `llm`, le deroule reste celui des regles : une reponse invalide du modele est relancee deux
fois, puis corrigee (evenement `garde-fou` du journal). Sur une panne passagere du service, la
correction est immediate, sans relance. Service injoignable, cle refusee ou 3 pannes de suite : la
production s'arrete avec un message clair. Meme arret si un outil echoue. Service fige : jusqu'a
3 minutes avant l'arret (9 minutes avec `LLM_THINKING=1`).

Tests (sans modele ni reseau exterieur) : `uv run pytest`.

Les outils qui livrent ou cherchent un fournisseur sont des stubs (ils renvoient un texte) ; la
commande, le suivi et le stock sont bien tenus. `fournir_pieces` tire un nombre aleatoire entre 1 et
5 — c'est ce qui cree la boucle du Fabricant.
