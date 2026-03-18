"""
Application settings using Pydantic Settings.
"""
from pathlib import Path
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .env_utils import EnvUtils


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.
    """
    # Server Configuration
    host: str = Field(alias="HOST", default="0.0.0.0")
    port: int = Field(alias="PORT", default=8080, ge=1, le=65535)
    workers: int = Field(alias="WORKERS", default=1, ge=1)

    # CORS
    cors_allowed_origins: str = Field(alias="CORS_ALLOWED_ORIGINS", default="*")

    # PostgreSQL Database
    database_url: str = Field(alias="DATABASE_URL")
    database_schema: str = Field(alias="DATABASE_SCHEMA", default="public")

    # Neo4j Configuration
    neo4j_uri: str = Field(alias="NEO4J_URI", default="bolt://localhost:7687")
    neo4j_user: str = Field(alias="NEO4J_USER", default="neo4j")
    neo4j_password: str = Field(alias="NEO4J_PASSWORD", default="password")
    neo4j_database: str = Field(alias="NEO4J_DATABASE", default="neo4j")
    neo4j_max_transaction_retry_time: int = Field(alias="NEO4J_MAX_TRANSACTION_RETRY_TIME", default=30, ge=5, le=120)
    neo4j_connection_acquisition_timeout: int = Field(alias="NEO4J_CONNECTION_ACQUISITION_TIMEOUT", default=30, ge=5, le=120)
    neo4j_max_connection_pool_size: int = Field(alias="NEO4J_MAX_CONNECTION_POOL_SIZE", default=50, ge=10, le=200)

    # Qdrant Configuration
    qdrant_host: str = Field(alias="QDRANT_HOST", default="localhost")
    qdrant_port: int = Field(alias="QDRANT_PORT", default=6333)
    qdrant_collection_name: str = Field(alias="QDRANT_COLLECTION_NAME", default="code_embeddings")

    # Embedding Configuration
    embedding_model: str = Field(alias="EMBEDDING_MODEL", default="sentence-transformers/all-MiniLM-L6-v2")
    embedding_dimension: int = Field(alias="EMBEDDING_DIMENSION", default=384)

    # Worker Configuration
    worker_poll_interval_seconds: int = Field(alias="WORKER_POLL_INTERVAL_SECONDS", default=5, ge=1)
    worker_enabled: bool = Field(alias="WORKER_ENABLED", default=True)
    worker_health_port: int = Field(alias="WORKER_HEALTH_PORT", default=8081, ge=1024, le=65535)
    max_concurrent_tasks: int = Field(alias="MAX_CONCURRENT_TASKS", default=1, ge=1, le=16)

    # Service loading (API containers don't need embedder/Neo4j/Qdrant)
    load_services: bool = Field(alias="LOAD_SERVICES", default=True)

    # Agent Service Integration
    agent_service_url: str = Field(alias="AGENT_SERVICE_URL", default="http://localhost:8080")
    agent_service_enabled: bool = Field(alias="AGENT_SERVICE_ENABLED", default=True)
    agent_service_timeout: int = Field(alias="AGENT_SERVICE_TIMEOUT", default=30, ge=1)

    # Performance Configuration
    thread_pool_max_workers: int = Field(alias="THREAD_POOL_MAX_WORKERS", default=8, ge=1, le=32)
    db_batch_size: int = Field(alias="DB_BATCH_SIZE", default=1000, ge=100, le=10000)
    neo4j_batch_size: int = Field(alias="NEO4J_BATCH_SIZE", default=1000, ge=100, le=10000)
    qdrant_batch_size: int = Field(alias="QDRANT_BATCH_SIZE", default=500, ge=10, le=5000)

    # Database Pool Configuration
    db_pool_size: int = Field(alias="DB_POOL_SIZE", default=10, ge=5, le=50)
    db_max_overflow: int = Field(alias="DB_MAX_OVERFLOW", default=20, ge=0, le=100)

    # Backpressure & Rate Limiting
    max_queue_depth: int = Field(alias="MAX_QUEUE_DEPTH", default=100, ge=10, le=1000)
    max_pending_tasks_per_user: int = Field(alias="MAX_PENDING_TASKS_PER_USER", default=10, ge=1, le=100)

    # Pipeline step timeouts (seconds)
    step_timeout_cloning: int = Field(alias="STEP_TIMEOUT_CLONING", default=300, ge=60, le=1800)
    step_timeout_parsing: int = Field(alias="STEP_TIMEOUT_PARSING", default=1800, ge=300, le=7200)
    step_timeout_sync_neo4j: int = Field(alias="STEP_TIMEOUT_SYNC_NEO4J", default=600, ge=60, le=3600)
    step_timeout_sync_qdrant: int = Field(alias="STEP_TIMEOUT_SYNC_QDRANT", default=600, ge=60, le=3600)
    step_timeout_default: int = Field(alias="STEP_TIMEOUT_DEFAULT", default=300, ge=60, le=3600)

    # Git Clone Configuration
    git_clone_temp_dir: str = Field(alias="GIT_CLONE_TEMP_DIR", default="/tmp/indexer_repos")
    git_clone_timeout_seconds: int = Field(alias="GIT_CLONE_TIMEOUT_SECONDS", default=300, ge=30)

    # Token Encryption
    token_encryption_key: Optional[str] = Field(alias="TOKEN_ENCRYPTION_KEY", default=None)

    # GitHub API Configuration
    github_api_base_url: str = Field(alias="GITHUB_API_BASE_URL", default="https://api.github.com")
    github_api_timeout_seconds: int = Field(alias="GITHUB_API_TIMEOUT_SECONDS", default=30, ge=5, le=120)
    github_api_max_retries: int = Field(alias="GITHUB_API_MAX_RETRIES", default=3, ge=0, le=10)
    github_sync_batch_size: int = Field(alias="GITHUB_SYNC_BATCH_SIZE", default=100, ge=10, le=100)

    # Diff-based re-indexing
    incremental_indexing_enabled: bool = Field(
        alias="INCREMENTAL_INDEXING_ENABLED",
        default=True,
        description="When True, enables diff-based incremental re-indexing. "
                    "When False, every indexing request does a full index from scratch."
    )
    auto_full_reindex_enabled: bool = Field(
        alias="AUTO_FULL_REINDEX_ENABLED",
        default=False,
        description="When True, auto full re-index after max_incremental_depth runs. "
                    "When False, incremental indexing chains indefinitely."
    )
    max_incremental_depth: int = Field(
        alias="MAX_INCREMENTAL_DEPTH",
        default=5,
        ge=1,
        le=50,
        description="Max chained incremental runs before auto full re-index. "
                    "Only enforced when auto_full_reindex_enabled is True."
    )

    # Logging
    log_level: str = Field(alias="LOG_LEVEL", default="INFO")

    # Secret Scanning Configuration
    secret_scanning_enabled: bool = Field(alias="SECRET_SCANNING_ENABLED", default=True)
    secret_scanning_base64_entropy_limit: float = Field(
        alias="SECRET_SCANNING_BASE64_ENTROPY_LIMIT", default=4.0, ge=0.0, le=8.0
    )
    secret_scanning_hex_entropy_limit: float = Field(
        alias="SECRET_SCANNING_HEX_ENTROPY_LIMIT", default=3.0, ge=0.0, le=8.0
    )
    secret_scanning_min_secret_length: int = Field(
        alias="SECRET_SCANNING_MIN_SECRET_LENGTH", default=5, ge=1, le=100
    )
    secret_scanning_redacted_placeholder: str = Field(
        alias="SECRET_SCANNING_REDACTED_PLACEHOLDER", default="***REDACTED***"
    )
    secret_scanning_disabled_filters: List[str] = Field(
        alias="SECRET_SCANNING_DISABLED_FILTERS",
        default=[
            "detect_secrets.filters.heuristic.is_likely_id_string",
            "detect_secrets.filters.heuristic.is_prefixed_with_dollar_sign",
            "detect_secrets.filters.heuristic.is_templated_secret",
        ],
    )
    secret_scanning_value_denylist: List[str] = Field(
        alias="SECRET_SCANNING_VALUE_DENYLIST",
        default=[
            "true", "false", "null", "none", "undefined",
            "yes", "no", "on", "off",
            "enabled", "disabled",
            "default", "example", "placeholder", "changeme",
            "test", "testing", "development", "production", "staging",
            "localhost",
        ],
    )
    secret_scanning_keyword_detector_enabled: bool = Field(
        alias="SECRET_SCANNING_KEYWORD_DETECTOR_ENABLED", default=False
    )
    secret_scanning_decode_and_rescan: bool = Field(
        alias="SECRET_SCANNING_DECODE_AND_RESCAN", default=True
    )
    secret_scanning_min_base64_length: int = Field(
        alias="SECRET_SCANNING_MIN_BASE64_LENGTH", default=16, ge=1
    )
    secret_scanning_min_hex_length: int = Field(
        alias="SECRET_SCANNING_MIN_HEX_LENGTH", default=20, ge=1
    )

    @field_validator('database_url')
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        if not v:
            raise ValueError('DATABASE_URL cannot be empty')
        if not v.startswith(('postgresql://', 'postgresql+psycopg://', 'postgresql+asyncpg://')):
            raise ValueError('DATABASE_URL must be a valid PostgreSQL connection string')
        return v

    @field_validator('neo4j_uri')
    @classmethod
    def validate_neo4j_uri(cls, v: str) -> str:
        if not v:
            raise ValueError('NEO4J_URI cannot be empty')
        if not v.startswith(('bolt://', 'bolt+s://', 'neo4j://', 'neo4j+s://')):
            raise ValueError('NEO4J_URI must be a valid Neo4j connection URI')
        return v

    @property
    def git_clone_path(self) -> Path:
        """Get the git clone temp directory as a Path object."""
        path = Path(self.git_clone_temp_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def cors_origins(self) -> list[str]:
        """Parse CORS origins from comma-separated string."""
        if self.cors_allowed_origins == "*":
            return ["*"]
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    model_config = SettingsConfigDict(
        env_file=EnvUtils.get_env_file_path(),
        extra="allow"
    )


settings = Settings()
