"""Application configuration loaded from environment variables.

All secrets come from the environment (or a local .env file which is never
committed). See .env.example at the repository root for documentation.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-please-32chars"
PLACEHOLDER_JWT_SECRETS = {
    DEFAULT_DEV_JWT_SECRET,
    "replace-with-a-long-random-string-at-least-32-chars",
}
PLACEHOLDER_MARKERS = ("change-me", "changeme", "replace-with", "replace_with", "placeholder")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Krikbuzz Live"
    app_env: str = "development"
    database_url: str = "postgresql+asyncpg://krikbuzz:krikbuzz@localhost:5432/krikbuzz"

    # Authentication
    jwt_secret_key: str = DEFAULT_DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days

    # Seeded demo admin. No admin is created when admin_password is empty.
    admin_email: str | None = "admin@krikbuzz.dev"
    admin_password: str | None = None
    admin_name: str = "Krikbuzz Admin"

    # CORS (comma separated). Production uses one origin so this can stay empty.
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Simulator / match rules
    simulator_enabled: bool = True
    simulator_interval_seconds: float = 2.5
    overs_per_innings: int = 5

    # AI provider
    llm_provider: str = "auto"  # auto | groq | gemini | none
    groq_api_key: str | None = None
    groq_model: str = "llama-3.1-8b-instant"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash-lite"
    ai_timeout_seconds: float = 12.0
    commentary_queue_size: int = 200
    moderation_timeout_seconds: float = 6.0

    # Optional override for the built React files. By default main.py looks for
    # <repo>/frontend/dist (or /app/frontend_dist inside the Docker image).
    frontend_dist_dir: str | None = None
    websocket_client_queue_size: int = 500
    websocket_send_timeout_seconds: float = 10.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}

    def validate_for_startup(self) -> None:
        """Refuse obviously unsafe production configuration."""
        if self.overs_per_innings < 1 or self.overs_per_innings > 50:
            raise RuntimeError("OVERS_PER_INNINGS must be between 1 and 50")
        if not (0.2 <= self.simulator_interval_seconds <= 60):
            raise RuntimeError("SIMULATOR_INTERVAL_SECONDS must be between 0.2 and 60")
        if self.admin_password and len(self.admin_password) < 8:
            raise RuntimeError("ADMIN_PASSWORD must be at least 8 characters when set")
        if self.is_production:
            secret = self.jwt_secret_key or ""
            lowered = secret.lower()
            is_placeholder = secret in PLACEHOLDER_JWT_SECRETS or any(
                marker in lowered for marker in PLACEHOLDER_MARKERS
            )
            if is_placeholder or len(secret) < 32:
                raise RuntimeError(
                    "JWT_SECRET_KEY must be set to a unique value of at least 32 characters in production "
                    "(do not use the example placeholder)"
                )


@lru_cache
def get_settings() -> Settings:
    return Settings()
