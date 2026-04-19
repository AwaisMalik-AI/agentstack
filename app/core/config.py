"""Application settings loaded from environment — no secrets in code."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, HttpUrl, PostgresDsn, RedisDsn, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: PostgresDsn = Field(
        ...,
        description="PostgreSQL connection URL",
    )
    REDIS_URL: RedisDsn = Field(
        default="redis://localhost:6379/0",
        description="Redis URL for cache / optional use",
    )

    SECRET_KEY: str = Field(..., min_length=32)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    LLM_PROVIDER: Literal["openai", "anthropic", "ollama"] = "openai"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str | None = None

    CELERY_BROKER_URL: str = Field(default="redis://localhost:6379/0")
    CELERY_RESULT_BACKEND: str = Field(default="redis://localhost:6379/1")

    MAX_AGENT_EXECUTION_TIME: int = Field(default=300, ge=1)
    MAX_TOOL_RETRIES: int = Field(default=3, ge=0)
    LOG_LEVEL: str = "INFO"

    # RAG / vector (customer support use case)
    VECTOR_DB_URL: HttpUrl | str = Field(
        default="http://localhost:8100",
        description="Chroma HTTP API base URL (host:port mapped from docker-compose)",
    )
    CHROMA_COLLECTION: str = Field(default="agentstack_kb")
    EMBEDDING_MODEL: str = Field(default="sentence-transformers/all-MiniLM-L6-v2")

    @field_validator("LLM_BASE_URL", mode="before")
    @classmethod
    def empty_str_to_none(cls, v: str | None) -> str | None:
        if v == "":
            return None
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
