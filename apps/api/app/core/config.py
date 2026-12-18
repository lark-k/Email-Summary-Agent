"""Application settings loaded from environment variables and `.env`."""

from collections.abc import Iterable
from datetime import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.models.enums import CategoryCode, Signal

MailSourceKind = Literal["file", "gmail"]
LLMProviderKind = Literal["fake", "openai"]
ClassifierProviderKind = Literal["fake", "jev"]
EmbeddingProviderKind = Literal["none", "fake", "openai"]
EmailSenderKind = Literal["file", "gmail"]
AuthModeKind = Literal["dev", "google"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]

MAX_RETENTION_DAYS = 3650
DEFAULT_SESSION_COOKIE = "email_digest_session"
# Gmail refuses a message larger than this. Oversized mail is still classified,
# but its raw bytes are not kept and a forward fails instead of sending a summary.
DEFAULT_FORWARD_MAX_BYTES = 25 * 1024 * 1024


class Settings(BaseSettings):
    # The repository-root `.env` is found from both the repo root and `apps/api`.
    model_config = SettingsConfigDict(
        env_file=("../../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mail_source: MailSourceKind = "file"
    llm_provider: LLMProviderKind = "fake"
    # Category probabilities. `fake` stays on this machine. `jev` calls TypeSafe.
    # Local runs and tests use `fake`; a deployment sets `jev`.
    classifier_provider: ClassifierProviderKind = "fake"
    # Recorded in the effective configuration. `fake` runs record `fake-keywords` instead.
    classifier_model: str = "jev-1.14.0"
    # A local installation with the trained bundles uses both workflows by default.
    # Keep the offline demo usable without the optional inference service.
    classification_url: str = ""
    # The isolated License lab opts in explicitly. Gmail never uses this transport.
    license_agent_url: str = ""
    license_agent_token: SecretStr | None = None
    email_sender: EmailSenderKind = "file"
    auth_mode: AuthModeKind = "dev"

    database_url: str = "postgresql+psycopg://email_digest:email_digest@127.0.0.1:5432/email_digest"

    # Comma-separated in the environment, e.g. `COMPANY_DOMAINS=example.com,example.cn`.
    # Company domains, the send time and retention can be changed in the console, which
    # then takes precedence; these are the defaults until an admin saves a value.
    company_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    timezone: str = "Asia/Shanghai"
    low_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    # Per-category thresholds, e.g. `LOW_CONFIDENCE_OVERRIDES=quote_new:0.8,invoice_new:0.75`.
    low_confidence_overrides: Annotated[dict[CategoryCode, float], NoDecode] = Field(
        default_factory=dict
    )
    # Most recent kept customer messages of a thread that are sent to the model.
    classification_max_messages: int = Field(default=10, ge=1, le=50)

    # Boost rules raise a thread's priority one level above its category default. Off until
    # validated on real samples. Domains (comma-separated) match the customer senders and
    # their subdomains; signals are model signal codes such as `follow_up`.
    priority_boost_enabled: bool = False
    priority_boost_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    priority_boost_signals: Annotated[list[Signal], NoDecode] = Field(default_factory=list)
    # Fixed From address of sent digests; incoming mail from it is dropped as a loop.
    digest_sender: str = "digest-agent@example.com"
    # Largest raw message that can be kept and forwarded. Larger mail is classified
    # from its text, and a forward of it fails as too large.
    forward_max_bytes: int = Field(default=DEFAULT_FORWARD_MAX_BYTES, ge=1)
    # Admin console address used for the links in digests.
    console_base_url: str = "http://localhost:5180"
    # Where `EMAIL_SENDER=file` writes digests, relative to the working directory.
    outbox_dir: Path = Path("outbox")

    # Worker schedule; times are in `timezone`. With `MAIL_SOURCE=file` each sync imports
    # this directory again, which changes nothing for mail already stored; unset, a sync
    # only processes mail that `import` stored.
    mail_import_dir: Path | None = None
    # Gmail ingestion, used when `MAIL_SOURCE=gmail`. The service account impersonates
    # the collector mailbox and requests gmail.readonly only.
    google_service_account_file: Path | None = None
    gmail_collector_user: str = ""
    # Mailbox the service account impersonates when EMAIL_SENDER=gmail, gmail.send only.
    gmail_sender_user: str = ""
    # service_account uses domain-wide delegation. oauth uses an encrypted refresh token.
    gmail_auth: Literal["service_account", "oauth"] = "service_account"
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    # Fernet key used only to encrypt stored OAuth refresh tokens.
    google_token_key: SecretStr | None = None
    # Where Google sends the console sign-in code. Defaults to the console callback.
    google_redirect_uri: str = ""
    # First sync lists mail newer than this many days. Later syncs use history.list.
    gmail_initial_lookback_days: int = Field(default=7, ge=1, le=365)
    # An expired historyId is listed again from the last success minus this many minutes.
    gmail_history_overlap_minutes: int = Field(default=15, ge=0, le=1440)
    # A listing that reaches either limit stops and resumes on the next sync.
    gmail_sync_max_pages: int = Field(default=50, ge=1, le=10000)
    gmail_sync_max_seconds: int = Field(default=120, ge=1, le=3600)
    sync_interval_minutes: int = Field(default=5, ge=1, le=60)
    classify_interval_minutes: int = Field(default=1, ge=1, le=60)
    # Delivers finalized digests that are not out yet, such as a revision an admin resent.
    send_interval_minutes: int = Field(default=1, ge=1, le=60)
    # Daily digests go out every day at this time, weekly digests on Mondays.
    digest_send_time: time = time(8, 0)
    # Longest wait for sync and classification before a digest; then it fails unsent.
    digest_wait_minutes: int = Field(default=30, ge=1, le=240)
    # Admins get an email after this many consecutive failed runs of a job, and at once
    # for a failure a retry cannot fix. Comma-separated addresses.
    job_alert_after_failures: int = Field(default=3, ge=1, le=100)
    alert_recipients: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Ad filter lists, comma-separated. Domains also match their subdomains; keywords
    # match the subject case-insensitively. The allow lists override ad rules only.
    allowed_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    allowed_senders: Annotated[list[str], NoDecode] = Field(default_factory=list)
    blocked_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    blocked_senders: Annotated[list[str], NoDecode] = Field(default_factory=list)
    blocked_keywords: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Body cleaning rules (TOML); the bundled `app/pipeline/cleaning_rules.toml` when unset.
    cleaning_rules_file: Path | None = None

    # Retention in days: mail bodies, example texts, held-out evaluation snapshots, delivery
    # and job logs, admin audit records. The daily retention job applies them.
    body_retention_days: int = Field(default=90, ge=1, le=MAX_RETENTION_DAYS)
    example_retention_days: int = Field(default=90, ge=1, le=MAX_RETENTION_DAYS)
    eval_retention_days: int = Field(default=180, ge=1, le=MAX_RETENTION_DAYS)
    log_retention_days: int = Field(default=365, ge=1, le=MAX_RETENTION_DAYS)
    audit_retention_days: int = Field(default=730, ge=1, le=MAX_RETENTION_DAYS)

    # TypeSafe Jev, used when `CLASSIFIER_PROVIDER=jev`. The key is never copied
    # into an effective configuration. The endpoint is `<TYPESAFE_BASE_URL>/v1/systemone`.
    typesafe_base_url: str = "https://api.typesafe.ai"
    typesafe_api_key: SecretStr | None = None
    # OpenAI-compatible model service, used when `LLM_PROVIDER=openai`. The chat
    # completions endpoint is `<LLM_BASE_URL>/chat/completions`.
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: SecretStr | None = None
    llm_model: str = "deepseek-chat"
    # Data processing region of the provider; only logged with each call.
    llm_region: str = ""
    llm_timeout_seconds: float = Field(default=30.0, gt=0)
    # Further attempts after a timeout, connection error, 429 or 5xx.
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_max_output_tokens: int = Field(default=1024, ge=1)
    # Prompt plus completion tokens per natural day in `timezone`, across all models.
    llm_daily_token_limit: int = Field(default=2_000_000, ge=1)
    # One reprocess or evaluation job classifies at most this many conversations.
    batch_size: int = Field(default=50, ge=1, le=1000)
    # Model calls in flight during that job. Results are written one at a time.
    batch_concurrency: int = Field(default=1, ge=1, le=32)
    # Where a parsing annotation is written as a regression case. Unset, the export is refused.
    parsing_cases_dir: Path | None = None
    # Prompt instructions and category distinctions (TOML); `app/llm/prompt_rules.toml`
    # when unset.
    llm_prompt_file: Path | None = None

    # Minimal example content. Each revision records the exact generation policy.
    example_redact_email: bool = True
    example_redact_phone: bool = True
    example_redact_account: bool = True
    example_redact_order: bool = True
    example_max_chars: int = Field(default=2000, ge=100, le=10000)
    example_max_messages: int = Field(default=3, ge=1, le=10)
    # Full-text retrieval from the activated example set. Copied into new snapshots.
    example_retrieval_limit: int = Field(default=5, ge=1, le=20)
    example_retrieval_min_score: float = Field(default=0.4, ge=0.0, le=1.0)
    example_retrieval_per_category: int = Field(default=2, ge=1, le=10)
    example_retrieval_pool: int = Field(default=40, ge=1, le=200)
    # Vector retrieval. `none` keeps full-text search. The key is never written into a snapshot.
    embedding_provider: EmbeddingProviderKind = "none"
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_api_key: SecretStr | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_timeout_seconds: float = Field(default=30.0, gt=0)
    embedding_interval_minutes: int = Field(default=5, ge=1, le=1440)
    # Release gate. Classification metrics wait until every expected category has this
    # many held-out cases; fewer cases require a person to sign. Drops are fractions.
    eval_min_cases_per_category: int = Field(default=20, ge=1, le=10000)
    eval_macro_f1_drop: float = Field(default=0.01, ge=0.0, le=1.0)
    eval_recall_drop: float = Field(default=0.03, ge=0.0, le=1.0)

    # Daily deterministic mining, counting distinct confirmed example-purpose threads.
    suggestion_lookback_days: int = Field(default=30, ge=1, le=365)
    suggestion_min_support: int = Field(default=3, ge=2, le=1000)
    suggestion_min_agreement: float = Field(default=0.8, gt=0.5, le=1)
    suggestion_hour: int = Field(default=3, ge=0, le=23)
    suggestion_minute: int = Field(default=0, ge=0, le=59)

    # Admin console sessions. Send the cookie over HTTPS only outside local development.
    session_ttl_hours: int = Field(default=12, ge=1, le=720)
    # Browsers share cookies across ports, including independent local deployments.
    session_cookie_name: str = Field(
        default=DEFAULT_SESSION_COOKIE, pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"
    )
    session_cookie_secure: bool = False

    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator(
        "company_domains",
        "allowed_domains",
        "allowed_senders",
        "blocked_domains",
        "blocked_senders",
        "blocked_keywords",
        "priority_boost_domains",
        "alert_recipients",
        mode="before",
    )
    @classmethod
    def _split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return value.split(",")
        return value

    @field_validator("priority_boost_signals", mode="before")
    @classmethod
    def _split_signals(cls, value: object) -> object:
        if isinstance(value, str):
            return _unique(v.strip().lower() for v in value.split(","))
        return value

    @field_validator("low_confidence_overrides", mode="before")
    @classmethod
    def _split_overrides(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        overrides: dict[str, str] = {}
        for item in value.split(","):
            if not item.strip():
                continue
            code, sep, threshold = item.partition(":")
            if not sep:
                raise ValueError(f"expected category:threshold, got {item.strip()!r}")
            overrides[code.strip().lower()] = threshold.strip()
        return overrides

    @field_validator("low_confidence_overrides")
    @classmethod
    def _check_overrides(cls, value: dict[CategoryCode, float]) -> dict[CategoryCode, float]:
        for code, threshold in value.items():
            if not 0.0 <= threshold <= 1.0:
                raise ValueError(f"threshold of {code.value} must be between 0 and 1")
        return value

    @field_validator(
        "company_domains", "allowed_domains", "blocked_domains", "priority_boost_domains"
    )
    @classmethod
    def _normalize_domains(cls, value: list[str]) -> list[str]:
        return _unique(raw.strip().lstrip("@").lower() for raw in value)

    @field_validator("allowed_senders", "blocked_senders")
    @classmethod
    def _normalize_senders(cls, value: list[str]) -> list[str]:
        return _unique(raw.strip().lower() for raw in value)

    @field_validator("blocked_keywords")
    @classmethod
    def _normalize_keywords(cls, value: list[str]) -> list[str]:
        return _unique(raw.strip() for raw in value)

    @field_validator("digest_send_time")
    @classmethod
    def _check_send_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("give the send time without an offset; TIMEZONE applies")
        return value.replace(second=0, microsecond=0)

    @field_validator("alert_recipients")
    @classmethod
    def _check_alert_recipients(cls, value: list[str]) -> list[str]:
        addresses = _unique(raw.strip().lower() for raw in value)
        for address in addresses:
            local, _, domain = address.partition("@")
            if not local or not domain:
                raise ValueError(f"not an email address: {address}")
        return addresses

    @field_validator(
        "cleaning_rules_file",
        "llm_prompt_file",
        "llm_api_key",
        "typesafe_api_key",
        "mail_import_dir",
        "google_service_account_file",
        "google_client_secret",
        "google_token_key",
        "parsing_cases_dir",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("llm_base_url", "typesafe_base_url", "console_base_url")
    @classmethod
    def _check_base_url(cls, value: str) -> str:
        url = value.strip().rstrip("/")
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"not an http(s) URL: {value}")
        return url

    @field_validator("llm_model")
    @classmethod
    def _check_model(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("model name is empty")
        return value.strip()

    @field_validator("gmail_collector_user", "gmail_sender_user")
    @classmethod
    def _normalize_collector(cls, value: str) -> str:
        address = value.strip().lower()
        if not address:
            return ""
        local, _, domain = address.partition("@")
        if not local or not domain or " " in address:
            raise ValueError(f"not an email address: {value}")
        return address

    @field_validator("digest_sender")
    @classmethod
    def _normalize_digest_sender(cls, value: str) -> str:
        address = value.strip().lower()
        local, _, domain = address.partition("@")
        if not local or not domain:
            raise ValueError(f"not an email address: {value}")
        return address

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {value}") from exc
        return value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def _unique(values: Iterable[str]) -> list[str]:
    """Non-empty values in first-seen order."""
    return list(dict.fromkeys(v for v in values if v))


@lru_cache
def get_settings() -> Settings:
    return Settings()
