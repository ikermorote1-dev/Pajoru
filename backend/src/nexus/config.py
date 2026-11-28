"""Runtime configuration from environment variables (prefix ``NEXUS_``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NEXUS_", env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"

    # storage
    database_url: str = "sqlite:///./var/nexus.db"
    redis_url: str | None = None
    object_store_path: Path = Path("./var/objects")

    # security
    secret_key: SecretStr | None = Field(
        default=None, description="Required in production; used to derive IP hashes and CSRF secrets."
    )
    session_ttl_hours: int = 72
    cookie_secure: bool = False
    public_read: bool = Field(
        default=False,
        description="Allow anonymous read-only access to market analytics (public demo deployments).",
    )
    cors_origins: list[str] = Field(default_factory=list)
    allow_registration: bool = False

    # rate limiting
    rate_limit_capacity: int = 120
    rate_limit_refill_per_s: float = 2.0

    # jobs
    embedded_worker: bool = True
    worker_poll_interval_s: float = 0.5
    job_visibility_timeout_s: int = 600

    # data providers
    binance_archive_base_url: str = "https://data.binance.vision"
    hyperliquid_api_url: str = "https://api.hyperliquid.xyz"
    provider_timeout_s: float = 30.0

    # AI layer (ADR-006): the offline provider needs no network and is always the last fallback
    llm_providers: list[str] = Field(
        default_factory=lambda: ["offline"],
        description="Fallback chain, e.g. ['anthropic', 'offline'].",
    )
    anthropic_api_key: SecretStr | None = None
    mfp_api_key: SecretStr | None = Field(
        default=None,
        description="Optional server-side MyFundedPerps key (self-hosted use); requests may send their own.",
    )
    anthropic_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_timeout_s: float = 120.0
    llm_monthly_budget_usd: float = 25.0

    # resource caps (abuse protection, R16)
    max_mc_paths: int = 20_000
    max_mc_horizon: int = 5_000
    max_grid_points: int = 400
    max_bars_per_request: int = 200_000

    # logging
    log_level: str = "INFO"
    log_json: bool = True

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.env == "production":
            if self.secret_key is None or len(self.secret_key.get_secret_value()) < 32:
                raise ValueError("NEXUS_SECRET_KEY (>= 32 chars) is required in production")
            if "change-me" in self.secret_key.get_secret_value().lower():
                raise ValueError("NEXUS_SECRET_KEY still holds the documented placeholder; generate a random one")
            if not self.cookie_secure:
                raise ValueError("NEXUS_COOKIE_SECURE must be true in production")
        return self

    @property
    def secret(self) -> bytes:
        if self.secret_key is not None:
            return self.secret_key.get_secret_value().encode()
        return b"nexus-development-secret-not-for-production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
