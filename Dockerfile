# ---------- Stage 1: build (uses uv, but the system Python 3.12) ----------
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

LABEL author="Ritik Sharma"

# Tell uv to NOT download a managed Python; use system python3.12 in the image
ENV UV_PYTHON_DOWNLOADS=0
ENV UV_LINK_MODE=copy

WORKDIR /app

# Install only transitive deps first for better layer caching
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Now add the project and install it into the already-created env
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# Pre-download the embedding model so it's cached in the image (no network needed at runtime)
RUN /app/.venv/bin/python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"

# (optional) compile .pyc in the builder
RUN /app/.venv/bin/python -m compileall -q /app


# ---------- Stage 2: runtime (NO uv; same system Python 3.12) ----------
FROM python:3.12-slim-bookworm AS runtime

LABEL author="Ritik Sharma"

WORKDIR /app

# Install required system packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    git \
    && rm -rf /var/lib/apt/lists/*

# Put the project venv first on PATH
ENV PATH="/app/.venv/bin:${PATH}"

# Copy the built app + its venv
COPY --from=builder /app /app

# Create temp directory for git clones
RUN mkdir -p /tmp/indexer_repos && chmod 777 /tmp/indexer_repos

# Start your app using the venv's Python (no uv needed in final image)
CMD ["python", "main.py"]
