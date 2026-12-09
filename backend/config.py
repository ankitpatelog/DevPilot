from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables and .env.

    Relative paths are resolved against the directory from which the
    application is started. Start Uvicorn from the project root.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Multi-Agent AI Engineer"
    debug: bool = False

    # Optional until the LLM client is added.
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    sandbox_image: str | None = None
    
    # Optional digest-pinned Docker image for testing proposals.
    sandbox_image: str | None = None

    workspace_dir: Path = Path("workspaces")
    database_path: Path = Path("data/engineering.db")

    max_repository_size_mb: int = Field(default=100, ge=1)
    max_file_size_bytes: int = Field(default=1_048_576, ge=1)

    git_clone_timeout_seconds: int = Field(default=120, ge=1)
    http_timeout_seconds: int = Field(default=15, ge=1)
    execution_timeout_seconds: int = Field(default=120, ge=1)
    max_agent_retries: int = Field(default=3, ge=0)

    allowed_file_extensions: list[str] = Field(default_factory=list)

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:8501",
            "http://127.0.0.1:8501",
        ]
    )

    @field_validator("workspace_dir", "database_path")
    @classmethod
    def validate_path(cls, value: Path) -> Path:
        if not str(value).strip():
            raise ValueError("Path cannot be empty.")
        return value.expanduser()

    @field_validator("allowed_file_extensions")
    @classmethod
    def normalize_extensions(cls, extensions: list[str]) -> list[str]:
        normalized: list[str] = []

        for extension in extensions:
            extension = extension.strip().lower()

            if not extension:
                raise ValueError("File extensions cannot be empty.")

            if not extension.startswith("."):
                extension = f".{extension}"

            normalized.append(extension)

        return normalized


@lru_cache
def get_settings() -> Settings:
    return Settings()