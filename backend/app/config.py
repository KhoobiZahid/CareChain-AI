"""Environment-based configuration. No secrets are hard-coded."""
from __future__ import annotations

import logging
import secrets
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("carechain.config")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CARECHAIN_", extra="ignore")

    env: str = "dev"  # dev | prod
    database_url: str = "sqlite:///./carechain.db"
    storage_backend: str = "local"  # local | firebase (adapter stub)
    storage_dir: str = "./storage_data"
    storage_encryption_key: str = ""  # Fernet key; empty = files stored unencrypted
    # Authentication mode: local (email+password stored here) | firebase (Firebase ID tokens only) | both
    auth_backend: str = "local"
    firebase_project_id: str = ""  # public identifier, NOT a secret
    firebase_web_api_key: str = ""  # public client key (served to apps via /config/public). Restrict it in Google Cloud console.
    firebase_check_revoked: bool = False  # extra network call per request; needs service-account credentials
    require_email_verified: bool = False  # require Firebase email verification (providers always need admin verification too)
    # Optional service account for admin actions only (disable user / revoke tokens). Path via GOOGLE_APPLICATION_CREDENTIALS.
    cors_origin_regex: str = r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"  # any local dev port (Flutter web/Vite)
    jwt_secret: str = ""
    jwt_expire_minutes: int = 60
    access_session_default_minutes: int = 30
    access_session_max_minutes: int = 240
    max_upload_mb: int = 25
    cors_origins: str = "http://localhost:5173,http://localhost:8000"
    ocr_dpi: int = 300
    llm_provider: str = "none"  # none | ollama | openai_compat
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "llama3.1"
    llm_api_key: str = ""
    handwriting_engine: str = "none"  # none | trocr
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""

    def firebase_enabled(self) -> bool:
        return self.auth_backend in ("firebase", "both") and bool(self.firebase_project_id)

    def local_auth_enabled(self) -> bool:
        return self.auth_backend in ("local", "both")

    def validate_production(self):
        """Refuse unsafe production configuration."""
        if self.env != "prod":
            return
        problems = []
        if not self.jwt_secret and self.local_auth_enabled():
            problems.append("CARECHAIN_JWT_SECRET is required")
        if not self.storage_encryption_key:
            problems.append("CARECHAIN_STORAGE_ENCRYPTION_KEY is required (medical files must be encrypted at rest)")
        if self.auth_backend in ("firebase", "both") and not self.firebase_project_id:
            problems.append("CARECHAIN_FIREBASE_PROJECT_ID is required for firebase auth")
        if "*" in self.cors_origins:
            problems.append("CARECHAIN_CORS_ORIGINS must not contain '*'")
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))

    def secret(self) -> str:
        if self.jwt_secret:
            return self.jwt_secret
        if self.env == "prod":
            raise RuntimeError("CARECHAIN_JWT_SECRET must be set in production")
        if not hasattr(self, "_dev_secret"):
            object.__setattr__(self, "_dev_secret", secrets.token_urlsafe(48))
            log.warning("CARECHAIN_JWT_SECRET not set: using a random per-process secret (dev only; tokens reset on restart)")
        return self._dev_secret  # type: ignore[attr-defined]


@lru_cache
def get_settings() -> Settings:
    return Settings()
