"""Single source of configuration (pydantic-settings). All feature flags live here."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
_PLACEHOLDERS = {"", "dev-only-secret", "change-me-to-a-long-random-string", "change-me-admin-token"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_ROOT.parent / ".env", extra="ignore")

    # Providers
    openai_api_key: SecretStr = SecretStr("")
    mistral_api_key: SecretStr = SecretStr("")
    openai_realtime_model: str = "gpt-realtime-2.1-mini"
    openai_realtime_voice: str = "marin"
    # How the end of the buyer's turn is detected (ADR-0042). server_vad replies after a fixed silence;
    # semantic_vad judges whether the sentence sounds finished and can wait up to 4 s on a question.
    voice_turn_detection: Literal["server_vad", "semantic_vad"] = "server_vad"
    voice_silence_ms: int = Field(700, ge=200, le=3000)  # server_vad only; 500 split paused sentences
    openai_transcribe_model: str = "gpt-4o-mini-transcribe"
    openai_text_fallback_model: str = "gpt-4o-mini"
    mistral_chat_model: str = "mistral-small-latest"
    mistral_embed_model: str = "mistral-embed"
    embed_dim: int = 1024

    # Database
    database_url: str = "postgresql+asyncpg://carsale:carsale@localhost:55432/carsale"

    # App
    app_env: str = "local"
    tenant_slug: str = "northgate"
    frontend_origins: str = "http://localhost:3000"
    session_signing_secret: SecretStr = SecretStr("dev-only-secret")
    admin_token: SecretStr = SecretStr("")
    demo_passcode: str = ""
    eval_key: SecretStr = SecretStr("")  # unlocks the eval trace; locally the admin token also works
    session_token_ttl_hours: int = 12  # also how long an interrupted conversation can be resumed
    trusted_proxy_hops: int = 0  # reverse proxies in front of us that append to X-Forwarded-For
    retention_days: int = 30  # conversations and lead phone numbers are purged after this; 0 keeps them
    db_statement_timeout_ms: int = 10_000

    # Guardrails / budgets
    session_token_budget: int = 800_000  # runaway guard; context size is managed by the handoff (ADR-0030)
    session_max_seconds: int = 3300  # voice rolls over to a new call here (provider cap is 60 min); text ends
    session_idle_seconds: int = 180
    handoff_interval_seconds: int = 900
    handoff_input_tokens: int = 20_000
    daily_budget_usd: float = 5.0
    session_budget_usd: float = 1.5  # one conversation can never use up the whole day
    max_concurrent_sessions: int = 3
    rate_limit_enabled: bool = True  # False only for local eval runs

    # Feature flags
    langfuse_enabled: bool = False
    sentry_enabled: bool = False
    semantic_search_enabled: bool = True
    guard_classifier_enabled: bool = True
    text_fallback_enabled: bool = True  # a lost voice call that cannot be reconnected continues as text
    backchannel_ducking_enabled: bool = False  # "mm-hmm" lowers the volume instead of cutting Ava off

    # Observability
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = "https://cloud.langfuse.com"
    langfuse_project_id: str = ""
    sentry_dsn: str = ""

    tenants_dir: Path = Field(default=BACKEND_ROOT / "tenants")

    @field_validator("database_url")
    @classmethod
    def _use_asyncpg(cls, url: str) -> str:
        """Hosts hand out postgres:// or postgresql:// URLs; the async engine needs the driver named."""
        scheme, sep, rest = url.partition("://")
        return f"postgresql+asyncpg://{rest}" if sep and scheme in ("postgres", "postgresql") else url

    @model_validator(mode="after")
    def _no_placeholder_secrets_when_hosted(self) -> Settings:
        if self.app_env == "local":
            return self
        secret = self.session_signing_secret.get_secret_value()
        if secret in _PLACEHOLDERS or len(secret) < 32:
            raise ValueError("SESSION_SIGNING_SECRET must be a random string of 32+ characters outside APP_ENV=local")
        if (admin := self.admin_token.get_secret_value()) and (admin in _PLACEHOLDERS or len(admin) < 16):
            raise ValueError("ADMIN_TOKEN is too weak for a hosted deployment")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
