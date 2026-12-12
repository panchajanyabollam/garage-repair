"""All runtime configuration, read from environment variables (see `.env.example`).

Every env var the product uses is declared here, even ones that later phases consume, so
`.env.example` and this file stay the single source of truth. Secrets are `SecretStr | None`
so local dev and tests run with fakes and no paid accounts (`USE_FAKES=true`).
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SERVICE_TOKEN_SECRET = "dev-only-service-token-secret-change-me-0123456789"  # noqa: S105


class Env(StrEnum):
    local = "local"
    test = "test"
    staging = "staging"
    production = "production"


class QueueBackend(StrEnum):
    redis = "redis"
    sqs = "sqs"
    memory = "memory"


class StaffSmsProvider(StrEnum):
    """Open decision D10: how owner/on-call alerts are sent. Config only, see docs/DECISIONS.md."""

    aws = "aws"
    retell = "retell"
    none = "none"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- product / runtime ---
    PRODUCT_NAME: str = "DoorDesk"
    ENV: Env = Env.local
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True
    PUBLIC_API_URL: str = "http://localhost:8000"
    PUBLIC_WEB_URL: str = "http://localhost:3000"
    USE_FAKES: bool = True
    GIT_SHA: str = "dev"

    # --- data ---
    PACKS_DIR: str = "packs"
    # Three roles (spec 5.6): app_user (RLS applies), admin_user (BYPASSRLS, admin console, audited),
    # migrator (owns tables, runs Alembic).
    DATABASE_URL: str = "postgresql+asyncpg://app_user:app_user@localhost:5432/doordesk"
    DATABASE_ADMIN_URL: str = "postgresql+asyncpg://admin_user:admin_user@localhost:5432/doordesk"
    DATABASE_MIGRATOR_URL: str = "postgresql+asyncpg://migrator:migrator@localhost:5432/doordesk"
    # Managed Postgres master user (RDS): only `app.cli db-bootstrap` uses it, to create the three roles.
    DATABASE_MASTER_URL: SecretStr | None = None
    REDIS_URL: str = "redis://localhost:6379/0"
    QUEUE_BACKEND: QueueBackend = QueueBackend.redis
    AWS_REGION: str = "us-east-1"
    AWS_ENDPOINT_URL: str | None = None  # localstack in dev
    S3_BUCKET: str = "doordesk-local"
    KMS_KEY_ID: str | None = None

    # --- Retell (voice + customer SMS) ---
    RETELL_API_KEY: SecretStr | None = None
    RETELL_LLM_WS_URL: str = "ws://localhost:8000/v1/voice/retell/llm"
    RETELL_EVENTS_URL: str = "http://localhost:8000/v1/voice/retell/events"
    RETELL_INBOUND_URL: str = "http://localhost:8000/v1/voice/retell/inbound"
    RETELL_SMS_EVENTS_URL: str = "http://localhost:8000/v1/sms/retell/events"
    RETELL_DEFAULT_VOICE_EN: str = "retell-Cimo"  # Panchu picked 2026-12-11
    RETELL_DEFAULT_VOICE_ES: str = "retell-default-es"
    # Answers calls to numbers we don't know (released, misconfigured). Unset: Retell's bound agent answers.
    RETELL_PLATFORM_VOICEMAIL_AGENT_ID: str | None = None

    # --- staff alerts (open decision) ---
    STAFF_SMS_PROVIDER: StaffSmsProvider = StaffSmsProvider.aws
    AWS_SMS_ORIGINATION_NUMBER: str | None = None

    # --- LLMs (model ids live in config, never in code) ---
    ANTHROPIC_API_KEY: SecretStr | None = None
    OPENAI_API_KEY: SecretStr | None = None
    LLM_VOICE_MODEL: str = "claude-haiku-5-5"
    LLM_ASYNC_MODEL: str = "claude-sonnet-5-5"
    LLM_FALLBACK_MODEL: str = "gpt-4.1-mini"
    LLM_FIRST_TOKEN_TIMEOUT_MS: int = 1500
    # "anthropic" (primary) or "fake" (scripted, offline). Unset: fake when USE_FAKES, else anthropic.
    LLM_PROVIDER: Literal["anthropic", "fake"] | None = None
    LLM_FALLBACK_PROVIDER: Literal["openai", "none"] = "openai"
    LLM_VOICE_EFFORT: Literal["low", "medium", "high"] = "low"
    LLM_VOICE_THINKING: Literal["disabled", "adaptive"] = "disabled"  # latency: off for live turns
    LLM_VOICE_MAX_TOKENS: int = 600
    LLM_REQUEST_TIMEOUT_S: float = 20.0
    # --- agent ---
    AGENT_MAX_TOOL_STEPS: int = 6
    CORE_API_URL: str = "http://localhost:8000"  # where the agent reaches the core API

    # --- service tokens (agent, workers -> core API) ---
    SERVICE_TOKEN_SECRET: SecretStr = SecretStr(_DEV_SERVICE_TOKEN_SECRET)
    SERVICE_TOKEN_TTL_S: int = 300

    # --- auth / billing / email ---
    CLERK_SECRET_KEY: SecretStr | None = None
    CLERK_PUBLISHABLE_KEY: str | None = None
    CLERK_WEBHOOK_SECRET: SecretStr | None = None
    # Session JWT verification (Clerk docs, manual JWT verification): JWKS = Frontend API URL +
    # /.well-known/jwks.json; or a PEM public key for networkless checks. ISSUER = the Frontend API URL.
    CLERK_ISSUER: str | None = None
    CLERK_JWKS_URL: str | None = None
    CLERK_JWT_KEY: str | None = None
    CLERK_AUTHORIZED_PARTIES: list[str] = []  # allowed `azp` origins, e.g. https://app.doordesk.com
    # Dev login (pick a demo user, no Clerk). Ignored in staging/production.
    AUTH_DEV_LOGIN: bool = True
    # Recording links for the dashboard: "s3" = S3 presigned URL; "proxy" = short-lived signed API URL
    # (local/dev, where the browser can't reach the S3 endpoint). Both expire in 5 minutes.
    RECORDING_URLS: Literal["s3", "proxy"] = "s3"
    BLOB_BACKEND: Literal["memory", "s3"] = "s3"
    STRIPE_SECRET_KEY: SecretStr | None = None
    STRIPE_WEBHOOK_SECRET: SecretStr | None = None
    # "fake" (in memory) or "stripe". Unset: fake when USE_FAKES, else stripe.
    BILLING_BACKEND: Literal["fake", "stripe"] | None = None
    # Price ids per plan code, overriding the plans table: {"tier1": {"base": "price_..", "metered": ".."}}
    STRIPE_PRICES: dict[str, dict[str, str]] = {}
    STRIPE_METER_EVENT_NAME: str = "doordesk_minutes"  # Billing Meter event_name for call minutes
    BILLING_TRIAL_DAYS: int = 14
    BILLING_GRACE_DAYS: int = 7  # dunning: past_due this long, then the tenant is paused
    # Buying real Retell numbers costs money: off unless explicitly enabled (fakes always "buy").
    RETELL_BUY_NUMBERS: bool = False
    # Safety cap on numbers in the whole Retell account (0 = no cap). Staging sets it so a public signup
    # page can't buy numbers past what was approved.
    RETELL_MAX_NUMBERS: int = 0
    # Before buying, take a number already on the Retell account that no agent answers and no company
    # uses (e.g. bought by hand in Retell's dashboard, which Retell requires for KYC).
    RETELL_ADOPT_UNASSIGNED_NUMBERS: bool = False
    POSTMARK_SERVER_TOKEN: SecretStr | None = None
    POSTMARK_INBOUND_SECRET: SecretStr | None = None
    SMTP_URL: str = "smtp://localhost:1025"  # mailpit in dev
    # fake: captured in memory; smtp: SMTP_URL (mailpit locally); ses: AWS SES (AWS_REGION, role creds);
    # postmark: POSTMARK_SERVER_TOKEN. Unset: fake when USE_FAKES, else ses.
    EMAIL_BACKEND: Literal["fake", "smtp", "ses", "postmark"] | None = None
    SES_CONFIGURATION_SET: str | None = None  # optional: SES event publishing (bounces, complaints)
    EMAIL_FROM: str = "DoorDesk <calls@doordesk.example>"
    # Customer texts go through this Retell SMS chat agent ("AI speaks first", message in {{message}}).
    RETELL_SMS_NOTIFY_AGENT_ID: str | None = None

    # --- Google / Microsoft / CRMs / lead sources ---
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: SecretStr | None = None
    GOOGLE_MAPS_API_KEY: SecretStr | None = None
    MS_CLIENT_ID: str | None = None
    MS_CLIENT_SECRET: SecretStr | None = None
    JOBBER_CLIENT_ID: str | None = None
    JOBBER_CLIENT_SECRET: SecretStr | None = None
    HCP_CLIENT_ID: str | None = None
    HCP_CLIENT_SECRET: SecretStr | None = None
    SERVICETITAN_CLIENT_ID: str | None = None
    SERVICETITAN_CLIENT_SECRET: SecretStr | None = None
    SERVICETITAN_APP_KEY: SecretStr | None = None
    THUMBTACK_CLIENT_ID: str | None = None
    THUMBTACK_CLIENT_SECRET: SecretStr | None = None
    ANGI_API_KEY: SecretStr | None = None
    GOOGLE_ADS_DEVELOPER_TOKEN: SecretStr | None = None
    GOOGLE_ADS_CLIENT_ID: str | None = None
    GOOGLE_ADS_CLIENT_SECRET: SecretStr | None = None

    # --- observability ---
    SENTRY_DSN: str | None = None
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    OTEL_EXPORTER_OTLP_ENDPOINT: str | None = None

    # --- workers ---
    WORKER_HEARTBEAT_FILE: str = "/tmp/doordesk-worker-heartbeat"  # noqa: S108
    WORKER_POLL_BLOCK_MS: int = 5000

    @property
    def is_deployed(self) -> bool:
        return self.ENV in (Env.staging, Env.production)

    @model_validator(mode="before")
    @classmethod
    def _blank_is_unset(cls, data: object) -> object:
        """An empty env var (e.g. a CI secret that isn't defined) means "not configured", not a key of ""."""
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(v, str) and v == "")}
        return data

    @model_validator(mode="after")
    def _no_dev_secrets_when_deployed(self) -> Settings:
        if self.is_deployed and self.SERVICE_TOKEN_SECRET.get_secret_value() == _DEV_SERVICE_TOKEN_SECRET:
            raise ValueError("SERVICE_TOKEN_SECRET must be set in staging/production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
