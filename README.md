> **Archived — not maintained.**
> Part of an internal AI code-intelligence platform built at Taazaa between
> December 2025 and March 2026. The project was discontinued internally and is
> published here with permission. The code is unchanged apart from removing environment
> files and a bundled model from history; only the repository names and README
> titles differ from the originals.

**The system:** repositories are parsed into a graph and a vector store, an MCP
server exposes that index to agents as tools, and a LangGraph agent answers
questions across the codebase.

| Service | Role |
|---|---|
| [repo-indexer](https://github.com/imaad786/repo-indexer) | Parses repositories into Neo4j + Qdrant |
| [repo-mcp-server](https://github.com/imaad786/repo-mcp-server) | Exposes the index to agents as MCP tools |
| [repo-agent](https://github.com/imaad786/repo-agent) | LangGraph agent, domain router, chat sessions |
| [auth-gateway](https://github.com/imaad786/auth-gateway) | JWT/JWKS authentication for the platform |

**My part in this repo:** I built the indexing pipeline, SHA-256 diff-based incremental re-indexing, secret detection and redaction before storage, TypeScript/JavaScript and Java support, and the API/worker split that made concurrent indexing possible.

---

> **Note on the embedding model.** The original internal repository committed a
> copy of `all-MiniLM-L6-v2` under `models/` so containers could start without
> network access. That 87 MB blob has been removed here. `Embedder._resolve_model_path`
> already falls back to the HuggingFace model name when no bundled copy is present,
> so the service downloads the model on first run instead. To restore the offline
> behaviour, place the model at `models/all-MiniLM-L6-v2/`.

---

# repo-indexer

A service to index code repositories into a graph (Neo4j) and a vector store (Qdrant), extract code symbols and relationships, and surface them for analysis and retrieval.

This README explains what the project is, how to configure and run it locally with `uvicorn`, how to run inside Docker, and how to manage database migrations with Alembic.

**Quick facts**

- Language: Python 3.12+
- Web framework: FastAPI
- Graph DB: Neo4j
- Vector DB: Qdrant
- Supported languages: Python, C#, TypeScript/JavaScript, Java
- Package manager: `uv` (dependencies in `pyproject.toml`)

**Repository layout (important files)**

- `main.py` - entrypoint used for local runs with `uvicorn`.
- `src/` - application package; FastAPI app is in `src.app`.
- `src/utils/settings.py` - application settings (loaded from env files).
- `pyproject.toml` - project metadata & dependencies.
- `Dockerfile` - multi-stage Dockerfile optimized with `uv` in builder stage.
- `alembic.ini`, `migrations/` & `migrations/env.py` - DB migrations.
- `.env.example` - example environment variables.

---

## Version

Current version: **0.3.0**

### Recent Changes
- **v0.2.0** - Diff-based incremental re-indexing with embedding cache, file dependency tracking, transitive dependency expansion, Neo4j/Qdrant selective sync, graph integrity validation, and incremental metrics
- **v0.1.1** - Add secret scanning and redaction for indexed source code
- **v0.1.0** - Initial release (multi-language code indexing with Neo4j and Qdrant)

---

**Prerequisites (local development)**

- Python 3.12
- Git
- [uv](https://docs.astral.sh/uv/) (package manager)
- PostgreSQL (or access to an existing instance)
- Neo4j (or access to an existing instance)
- Qdrant (or access to an existing instance)
- Optional: Docker & Docker Compose for containerized runs

---

## Environment & configuration

The app reads environment variables using `pydantic-settings`. `EnvUtils` picks an env file according to `APP_PROFILE`. For local development, create a `.env.local` (or set environment variables directly).

Copy the example and edit values:

```bash
cp .env.example .env.local
```

See `.env.example` for all available configuration options.

---

## Local development

1. Install dependencies:

```bash
uv sync
```

2. Run migrations (see below) to prepare the DB.

3. Start the app using `uvicorn` (project `main.py` uses `uvicorn.run`):

```bash
python main.py
# or directly with uvicorn if you want reload or other flags
uvicorn src.app:app --host 0.0.0.0 --port 8080 --workers 1
```

4. Visit API docs:

- Open `http://localhost:8080/docs` (Swagger UI)
- Open `http://localhost:8080/redoc` (ReDoc)

---

## Docker

Build and run the container:

```bash
docker build -t taazaa-ai-indexer .
docker run -p 8080:8080 --env-file .env.local taazaa-ai-indexer
```

---

## Database migrations (Alembic + SQLModel)

Migrations are configured in `alembic.ini` and `migrations/env.py` reads `settings.database_url` to connect. Typical workflow:

1. Configure `.env.local` with `DATABASE_URL` and `DATABASE_SCHEMA`.
2. Ensure virtualenv is active and package is importable (so Alembic can import `src`):

```bash
source .venv/bin/activate
export PYTHONPATH=$(pwd)
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

Notes:

- `migrations/env.py` sets `include_schemas=True` and filters by `settings.database_schema`; make sure `DATABASE_SCHEMA` exists or grant rights to create it.
- For CI/CD use `alembic upgrade head` with the same `DATABASE_URL`.
