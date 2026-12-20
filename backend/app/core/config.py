from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEV_JWT_SECRET = "dev-only-change-me-0123456789abcdef"  # noqa: S105 - documented local-only default
DEV_ERP_READ_TOKEN = "dev-erp-read-token"  # noqa: S105
DEV_ERP_WRITE_TOKEN = "dev-erp-write-token"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["local", "test", "demo", "production"] = "local"
    database_url: str = "postgresql+asyncpg://p2p_app:p2p_app@localhost:5404/p2p"
    database_owner_url: str = "postgresql+asyncpg://p2p_owner:p2p_owner@localhost:5404/p2p"

    auth_mode: Literal["demo", "oidc"] = "demo"
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    jwt_ttl_minutes: int = 240
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3104"])

    world_dir: Path = REPO_ROOT / "data/world"
    reports_dir: Path = REPO_ROOT / "docs/eval"

    # Mock ERP. Two tokens on purpose: the agent, the MCP server and matching only ever hold the read token,
    # which the ERP refuses for every write. Only the workflow worker holds the write token.
    erp_url: str = "http://localhost:9401"
    erp_read_token: SecretStr = SecretStr(DEV_ERP_READ_TOKEN)
    erp_write_token: SecretStr = SecretStr("")
    erp_timeout_s: float = 5.0

    # Notifications: email through SMTP (Mailpit locally) and Slack-style incoming webhooks.
    smtp_host: str = "localhost"
    smtp_port: int = 9403
    mail_from: str = "ap@larkspur.example"
    slack_webhook_url: str = "http://localhost:9401/slack/webhook"

    # Workflow
    worker_concurrency: int = 4
    worker_poll_s: float = 0.5
    job_lease_s: int = 120
    job_max_attempts: int = 5
    retry_base_s: float = 2.0

    # Policy (see docs/adr/0003 and app/domain/policy.py)
    stp_limit: Decimal = Decimal("5000")
    extraction_min_confidence: float = 0.85

    # LLM: replay (default, no network, $0), live (real API calls), record (live + save fixtures)
    llm_mode: Literal["replay", "live", "record"] = "replay"
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_max_tokens: int = 8000
    llm_fixtures_dir: Path = REPO_ROOT / "backend/fixtures/llm"
    # The exception agent: "auto" runs Claude when it can (live/record, or replay with a recording) and the
    # deterministic playbook otherwise; "playbook" never calls a model.
    agent_mode: Literal["auto", "playbook"] = "auto"
    agent_max_turns: int = 12
    price_input_per_mtok: float = 4.0
    price_output_per_mtok: float = 20.0

    uploads_enabled: bool = True
    max_upload_bytes: int = 5_000_000
    rate_limit_per_minute: int = 900
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if len(self.jwt_secret.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters")
        return self

    def require_private_secrets(self, *names: Literal["jwt_secret", "erp_read_token", "erp_write_token"]) -> None:
        """Refuse to start in production with a documented dev default. Each process names the secrets it uses."""
        if self.environment != "production":
            return
        defaults = {
            "jwt_secret": DEV_JWT_SECRET,
            "erp_read_token": DEV_ERP_READ_TOKEN,
            "erp_write_token": DEV_ERP_WRITE_TOKEN,
        }
        for name in names:
            value = getattr(self, name).get_secret_value()
            if not value or value == defaults[name]:
                raise ValueError(f"{name.upper()} must be set to a private value in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
