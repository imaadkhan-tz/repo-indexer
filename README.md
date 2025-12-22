# Taazaa AI — Code Indexer Service

A production-ready service to index code repositories into a graph (Neo4j) and a vector store (Qdrant), extract code symbols and relationships, and surface them for analysis and retrieval.

This README explains what the project is, how to configure and run it locally with `uvicorn`, how to run inside Docker, and how to manage database migrations with Alembic.

**Quick facts**

- Language: Python 3.12+
- Web framework: FastAPI
- Graph DB: Neo4j
- Vector DB: Qdrant
- Primary packages managed via `pyproject.toml` (PEP 621)

**Repository layout (important files)**

- `main.py` — entrypoint used for local runs with `uvicorn`.
- `src/` — application package; FastAPI app is in `src.app`.
- `src/utils/settings.py` — application settings (loaded from env files).
- `pyproject.toml` — project metadata & dependencies.
- `Dockerfile` — multi-stage Dockerfile optimized with `uv` in builder stage.
- `alembic.ini`, `migrations/` & `migrations/env.py` — DB migrations.
- `.env.example` — example environment variables.

---

**Prerequisites (local development)**

- Python 3.12
- Git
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
# Edit .env.local with DB / Neo4j / Qdrant credentials and any tuning params
```

Key environment variables added in `.env.example`:

- `DATABASE_URL` — SQLAlchemy connection string for Postgres (e.g. `postgresql+psycopg://user:pass@host:5432/db`)
- `DATABASE_SCHEMA` — DB schema used for Alembic and models
- `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` — Neo4j connection
- `QDRANT_HOST`, `QDRANT_PORT`, `QDRANT_COLLECTION_NAME` — Qdrant connection
- `THREAD_POOL_MAX_WORKERS` — max worker threads used by file analyzer
- `DB_BATCH_SIZE`, `NEO4J_BATCH_SIZE`, `QDRANT_BATCH_SIZE` — batch sizes for bulk operations
- `WORKER_ENABLED` — enable background indexing worker

Note: `WORKER_MAX_RETRIES` was intentionally removed — repositories can be retried unlimited times.

---

## Local development: venv + run

1. Create a virtualenv and install deps (recommended):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
# uv is used in the Docker builder but not required to run app locally; install project deps
pip install -U pip
pip install -e .
# if you prefer pip from pyproject: pip install -r requirements.txt (project ships uv lock flavor)
```

Or use `uv` to create the venv and install deps:

```bash
pip install uv
uv sync
source .venv/bin/activate
```

2. Run migrations (see migrations section) to prepare the DB.

3. Start the app using `uvicorn` (project `main.py` uses `uvicorn.run`):

```bash
python main.py
# or directly with uvicorn if you want reload or other flags
uvicorn src.app:app --host 0.0.0.0 --port 8081 --workers 1
```

4. Visit API docs:

- Open `http://localhost:8081/docs` (Swagger UI)
- Open `http://localhost:8081/redoc` (ReDoc)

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

---
