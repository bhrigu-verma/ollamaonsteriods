"""
Atlas Configuration Management.

All configuration is loaded from environment variables with sensible defaults.
Secrets are never logged or exposed in error messages.
"""

from __future__ import annotations

from enum import Enum
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(str, Enum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class AtlasSettings(BaseSettings):
    """Root configuration — loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="ATLAS_",
        case_sensitive=False,
        extra="ignore",
    )

    # ── General ──────────────────────────────────────────────────────────────
    environment: Environment = Environment.DEVELOPMENT
    log_level: LogLevel = LogLevel.INFO
    debug: bool = False
    app_name: str = "Atlas"
    company_name: str = "Your Company"

    # ── API Server ───────────────────────────────────────────────────────────
    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 4
    cors_origins: list[str] = ["http://localhost:3000"]

    # ── PostgreSQL ───────────────────────────────────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "atlas"
    postgres_password: SecretStr = SecretStr("atlas_dev")
    postgres_db: str = "atlas"

    @property
    def postgres_url(self) -> str:
        pwd = self.postgres_password.get_secret_value()
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{pwd}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def postgres_url_sync(self) -> str:
        pwd = self.postgres_password.get_secret_value()
        return (
            f"postgresql://{self.postgres_user}:{pwd}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # ── Redis ────────────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    redis_stream_max_len: int = 100_000

    # ── Qdrant ───────────────────────────────────────────────────────────────
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_prefix: str = "atlas"
    embedding_dimension: int = 1024

    # ── Neo4j ────────────────────────────────────────────────────────────────
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("neo4j_dev")

    # ── Anthropic (Claude) ───────────────────────────────────────────────────
    anthropic_api_key: SecretStr = SecretStr("")
    claude_opus_model: str = "claude-sonnet-4-20250514"
    claude_sonnet_model: str = "claude-sonnet-4-20250514"
    claude_max_tokens: int = 8192
    claude_temperature: float = 0.1

    # ── Embeddings ───────────────────────────────────────────────────────────
    embedding_provider: str = "voyage"  # "voyage" or "openai"
    voyage_api_key: SecretStr = SecretStr("")
    voyage_model: str = "voyage-3-large"
    openai_api_key: SecretStr = SecretStr("")
    openai_embedding_model: str = "text-embedding-3-large"

    # ── GitHub ───────────────────────────────────────────────────────────────
    github_token: SecretStr = SecretStr("")
    github_org: str = ""
    github_app_id: str = ""
    github_app_private_key: SecretStr = SecretStr("")
    github_webhook_secret: SecretStr = SecretStr("")
    github_api_base_url: str = "https://api.github.com"

    # ── Jira ─────────────────────────────────────────────────────────────────
    jira_base_url: str = ""
    jira_username: str = ""
    jira_api_token: SecretStr = SecretStr("")
    jira_webhook_secret: SecretStr = SecretStr("")

    # ── Slack ────────────────────────────────────────────────────────────────
    slack_bot_token: SecretStr = SecretStr("")
    slack_app_token: SecretStr = SecretStr("")
    slack_signing_secret: SecretStr = SecretStr("")
    slack_allowed_channels: list[str] = Field(
        default_factory=lambda: [
            "engineering",
            "architecture",
            "incidents",
            "backend",
            "infrastructure",
        ]
    )

    # ── Confluence ───────────────────────────────────────────────────────────
    confluence_base_url: str = ""
    confluence_username: str = ""
    confluence_api_token: SecretStr = SecretStr("")

    # ── Context Assembly ─────────────────────────────────────────────────────
    max_context_tokens: int = 150_000
    max_retrieval_results: int = 50
    full_document_expansion: bool = True
    staleness_threshold_days: int = 540  # 18 months

    # ── Security ─────────────────────────────────────────────────────────────
    jwt_secret_key: SecretStr = SecretStr("change-me-in-production")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24  # 24 hours
    api_key_hash_rounds: int = 12
    encryption_key: SecretStr = SecretStr("")

    # ── Rate Limiting ────────────────────────────────────────────────────────
    rate_limit_per_minute: int = 30
    rate_limit_per_hour: int = 500

    @field_validator("environment", mode="before")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        return v.lower()

    @property
    def is_production(self) -> bool:
        return self.environment == Environment.PRODUCTION


@lru_cache(maxsize=1)
def get_settings() -> AtlasSettings:
    """Singleton settings instance — cached after first call."""
    return AtlasSettings()
