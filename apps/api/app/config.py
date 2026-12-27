from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://twiggy:twiggy@localhost:5432/twiggy_genie"
    allow_sqlite_fallback: bool = False
    backup_database_url: str = "sqlite:///./twiggy_dev.db"
    app_env: str = "development"
    mcp_resource_url: str = "http://localhost:8000/mcp"
    mcp_issuer_url: str = "http://localhost:8000"
    mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost:8000", "127.0.0.1:8000"]
    )
    mcp_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:6274",
            "http://127.0.0.1:6274",
        ]
    )
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    ollama_base_url: str | None = None
    ollama_model: str = "qwen2.5:7b"
    agent_mode: str = "auto"
    agent_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    order_simulator_interval_seconds: float = Field(default=1.0, ge=0, le=60)

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_postgres_driver(cls, value: str) -> str:
        for scheme in ("postgres://", "postgresql://"):
            if value.lower().startswith(scheme):
                return "postgresql+psycopg://" + value[len(scheme) :]
        return value

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
