from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Neuro Learn AI API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"
    API_V1_PREFIX: str = "/api/v1"

    # CORS
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Authentication & Security
    JWT_SECRET_KEY: str = "dev-only-change-me-to-a-32-plus-byte-random-secret"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30
    AUTH_RATE_LIMIT_REQUESTS: int = 20
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 60

    # Database (PostgreSQL + pgvector)
    DATABASE_URL: str = "postgresql+asyncpg://neurolearn:neurolearn@localhost:5432/neurolearn"
    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10

    # Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    # Object Storage (local filesystem or S3-compatible)
    STORAGE_PROVIDER: Literal["local", "s3"] = "local"
    LOCAL_STORAGE_PATH: str = "D:/Neuro-Learn/.storage"
    S3_ENDPOINT_URL: str | None = None
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_ACCESS_KEY: str | None = None
    S3_BUCKET_NAME: str = "neurolearn-documents"
    S3_REGION: str = "auto"

    # Document Ingestion & Background Execution
    MAX_UPLOAD_SIZE_MB: int = 25
    INGESTION_EXECUTION_MODE: Literal["celery", "background"] = "celery"
    CELERY_TASK_ALWAYS_EAGER: bool = False

    # AI Provider Abstraction
    AI_LLM_PROVIDER: Literal["local_grounded", "openai", "gemini", "anthropic"] = "local_grounded"
    AI_LLM_MODEL: str = "local-grounded-v1"
    AI_EMBEDDING_PROVIDER: Literal["local_hash", "openai", "gemini"] = "local_hash"
    AI_EMBEDDING_MODEL: str = "local-hash-1536"
    AI_EMBEDDING_DIMENSIONS: int = 1536
    AI_STT_PROVIDER: Literal["local_browser", "openai"] = "local_browser"
    AI_TTS_PROVIDER: Literal["local_browser", "openai"] = "local_browser"
    AI_OCR_PROVIDER: str = "local"
    OPENAI_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    ANTHROPIC_API_KEY: str | None = None

    # Coding Lab Isolated Sandbox
    SANDBOX_PROVIDER: Literal["subprocess_isolated", "docker"] = "subprocess_isolated"
    SANDBOX_TIMEOUT_SECONDS: float = 3.0
    SANDBOX_MAX_OUTPUT_BYTES: int = 16384
    SANDBOX_TEMP_DIR: str = "D:/Neuro-Learn/.cache/sandbox"
    SANDBOX_DOCKER_IMAGE: str = "python:3.12-alpine"

    # Knowledge Engine / RAG Chunking
    RAG_CHUNK_SIZE: int = 900
    RAG_CHUNK_OVERLAP: int = 150

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
