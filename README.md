# Taazaa AI - Code Indexer Service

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

Current version: **0.2.0**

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
