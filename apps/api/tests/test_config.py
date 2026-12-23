from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.models.enums import CategoryCode, Signal

ENV_VARS = (
    "MAIL_SOURCE",
    "LLM_PROVIDER",
    "LLM_REQUIRE_REAL",
    "EMAIL_SENDER",
    "AUTH_MODE",
    "DATABASE_URL",
    "COMPANY_DOMAINS",
    "TIMEZONE",
    "LOW_CONFIDENCE_THRESHOLD",
    "LOW_CONFIDENCE_OVERRIDES",
    "CLASSIFICATION_MAX_MESSAGES",
    "PRIORITY_BOOST_ENABLED",
    "PRIORITY_BOOST_DOMAINS",
    "PRIORITY_BOOST_SIGNALS",
    "DIGEST_SENDER",
    "CONSOLE_BASE_URL",
    "OUTBOX_DIR",
    "MAIL_IMPORT_DIR",
    "GOOGLE_SERVICE_ACCOUNT_FILE",
    "GMAIL_COLLECTOR_USER",
    "GMAIL_SENDER_USER",
    "GMAIL_AUTH",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_TOKEN_KEY",
    "GOOGLE_REDIRECT_URI",
    "GMAIL_INITIAL_LOOKBACK_DAYS",
    "GMAIL_HISTORY_OVERLAP_MINUTES",
    "GMAIL_SYNC_MAX_PAGES",
    "GMAIL_SYNC_MAX_SECONDS",
    "SYNC_INTERVAL_MINUTES",
    "CLASSIFY_INTERVAL_MINUTES",
    "SEND_INTERVAL_MINUTES",
    "DIGEST_SEND_TIME",
    "DIGEST_WAIT_MINUTES",
    "JOB_ALERT_AFTER_FAILURES",
    "ALERT_RECIPIENTS",
    "SESSION_TTL_HOURS",
    "SESSION_COOKIE_SECURE",
    "ALLOWED_DOMAINS",
    "ALLOWED_SENDERS",
    "BLOCKED_DOMAINS",
    "BLOCKED_SENDERS",
    "BLOCKED_KEYWORDS",
    "CLEANING_RULES_FILE",
    "BODY_RETENTION_DAYS",
    "EVAL_RETENTION_DAYS",
    "EVAL_MAX_CHARS",
    "EVAL_MAX_MESSAGES",
    "LOG_RETENTION_DAYS",
    "AUDIT_RETENTION_DAYS",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_REGION",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "LLM_TEMPERATURE",
    "LLM_MAX_OUTPUT_TOKENS",
    "LLM_DAILY_TOKEN_LIMIT",
    "BATCH_SIZE",
    "BATCH_CONCURRENCY",
    "PARSING_CASES_DIR",
    "LLM_PROMPT_FILE",
    "EVAL_MIN_CASES_PER_CATEGORY",
    "EVAL_MACRO_F1_DROP",
    "EVAL_RECALL_DROP",
    "LOG_LEVEL",
    "LOG_FORMAT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def make_settings(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_defaults_use_local_implementations() -> None:
    settings = make_settings()

    assert settings.mail_source == "file"
    assert settings.llm_provider == "fake"
    assert settings.llm_require_real is False
    assert settings.email_sender == "file"
    assert settings.auth_mode == "dev"
    assert settings.database_url == (
        "postgresql+psycopg://email_digest:email_digest@127.0.0.1:5432/email_digest"
    )
    assert settings.company_domains == []
    assert settings.timezone == "Asia/Shanghai"
    assert settings.tz == ZoneInfo("Asia/Shanghai")
    assert settings.low_confidence_threshold == 0.70
    assert settings.low_confidence_overrides == {}
    assert settings.classification_max_messages == 10
    assert settings.priority_boost_enabled is False
    assert settings.priority_boost_domains == settings.priority_boost_signals == []
    assert settings.digest_sender == "digest-agent@example.com"
    assert settings.console_base_url == "http://localhost:5180"
    assert settings.outbox_dir == Path("outbox")
    assert settings.mail_import_dir is None
    assert settings.google_service_account_file is None
    assert settings.gmail_collector_user == ""
    assert settings.gmail_sender_user == ""
    assert settings.gmail_auth == "service_account"
    assert settings.google_client_id == ""
    assert settings.google_client_secret is None
    assert settings.google_token_key is None
    assert settings.google_redirect_uri == ""
    assert settings.gmail_initial_lookback_days == 7
    assert settings.gmail_history_overlap_minutes == 15
    assert (settings.gmail_sync_max_pages, settings.gmail_sync_max_seconds) == (50, 120)
    assert settings.sync_interval_minutes == 5
    assert settings.classify_interval_minutes == 1
    assert settings.send_interval_minutes == 1
    assert settings.digest_send_time == time(8, 0)
    assert settings.digest_wait_minutes == 30
    assert settings.job_alert_after_failures == 3
    assert settings.alert_recipients == []
    assert settings.session_ttl_hours == 12
    assert settings.session_cookie_secure is False
    assert settings.allowed_domains == settings.blocked_domains == []
    assert settings.allowed_senders == settings.blocked_senders == []
    assert settings.blocked_keywords == []
    assert settings.cleaning_rules_file is None
    assert settings.body_retention_days == 90
    assert (settings.eval_max_chars, settings.eval_max_messages) == (2000, 3)
    assert (settings.eval_retention_days, settings.log_retention_days) == (180, 365)
    assert settings.audit_retention_days == 730
    assert settings.llm_base_url == "https://api.deepseek.com"
    assert settings.llm_api_key is None
    assert settings.llm_model == "deepseek-chat"
    assert settings.llm_region == ""
    assert settings.llm_timeout_seconds == 30.0
    assert settings.llm_max_retries == 2
    assert settings.llm_temperature == 0.0
    assert settings.llm_max_output_tokens == 1024
    assert settings.llm_daily_token_limit == 2_000_000
    assert settings.batch_size == 50
    assert settings.batch_concurrency == 1
    assert settings.parsing_cases_dir is None
    assert settings.llm_prompt_file is None
    assert settings.log_level == "INFO"
    assert settings.log_format == "json"


def test_log_level_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", " debug ")

    assert make_settings().log_level == "DEBUG"


@pytest.mark.parametrize(("name", "value"), [("LOG_LEVEL", "verbose"), ("LOG_FORMAT", "xml")])
def test_unknown_logging_option_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_switches_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_SOURCE", "gmail")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("EMAIL_SENDER", "gmail")
    monkeypatch.setenv("AUTH_MODE", "google")

    settings = make_settings()

    assert settings.mail_source == "gmail"
    assert settings.llm_provider == "openai"
    assert settings.email_sender == "gmail"
    assert settings.auth_mode == "google"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAIL_SOURCE", "imap"),
        ("LLM_PROVIDER", "anthropic"),
        ("EMAIL_SENDER", "smtp"),
        ("AUTH_MODE", "none"),
    ],
)
def test_unknown_switch_value_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_company_domains_are_split_and_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPANY_DOMAINS", " Example.COM, @example.cn,,example.com ")

    assert make_settings().company_domains == ["example.com", "example.cn"]


def test_company_domains_accept_list() -> None:
    settings = make_settings(company_domains=["@Example.com", "example.com"])

    assert settings.company_domains == ["example.com"]


def test_filter_lists_are_split_and_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_DOMAINS", "@Northwind.example,northwind.example")
    monkeypatch.setenv("BLOCKED_DOMAINS", " Promo-Blast.example ,")
    monkeypatch.setenv("ALLOWED_SENDERS", " VIP@Partner.example ")
    monkeypatch.setenv("BLOCKED_SENDERS", "News@Deals.example,news@deals.example")
    monkeypatch.setenv("BLOCKED_KEYWORDS", " 限时特惠 , Limited Time Offer,,限时特惠")

    settings = make_settings()

    assert settings.allowed_domains == ["northwind.example"]
    assert settings.blocked_domains == ["promo-blast.example"]
    assert settings.allowed_senders == ["vip@partner.example"]
    assert settings.blocked_senders == ["news@deals.example"]
    assert settings.blocked_keywords == ["限时特惠", "Limited Time Offer"]


def test_unknown_timezone_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIMEZONE", "Mars/Olympus_Mons")

    with pytest.raises(ValidationError):
        make_settings()


def test_timezone_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIMEZONE", "UTC")

    assert make_settings().tz == ZoneInfo("UTC")


@pytest.mark.parametrize("value", ["-0.1", "1.5"])
def test_confidence_threshold_must_be_within_unit_range(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("LOW_CONFIDENCE_THRESHOLD", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_confidence_overrides_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOW_CONFIDENCE_OVERRIDES", " Quote_New : 0.8 ,, invoice_new:0.75 ")

    assert make_settings().low_confidence_overrides == {
        CategoryCode.QUOTE_NEW: 0.8,
        CategoryCode.INVOICE_NEW: 0.75,
    }


@pytest.mark.parametrize("value", ["quote_new", "quote:0.8", "quote_new:high", "quote_new:1.2"])
def test_invalid_confidence_override_is_rejected(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("LOW_CONFIDENCE_OVERRIDES", value)

    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.parametrize("value", ["0", "51"])
def test_classification_max_messages_is_bounded(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("CLASSIFICATION_MAX_MESSAGES", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_priority_boost_settings_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRIORITY_BOOST_ENABLED", "true")
    monkeypatch.setenv("PRIORITY_BOOST_DOMAINS", " @VIP.example, vip.example,,partner.example ")
    monkeypatch.setenv("PRIORITY_BOOST_SIGNALS", " Follow_Up ,, mentions_deadline,follow_up")

    settings = make_settings()

    assert settings.priority_boost_enabled is True
    assert settings.priority_boost_domains == ["vip.example", "partner.example"]
    assert settings.priority_boost_signals == [Signal.FOLLOW_UP, Signal.MENTIONS_DEADLINE]


def test_unknown_priority_boost_signal_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRIORITY_BOOST_SIGNALS", "follow_up,urgent")

    with pytest.raises(ValidationError):
        make_settings()


def test_digest_sender_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIGEST_SENDER", " Digest@Example.COM ")

    assert make_settings().digest_sender == "digest@example.com"


@pytest.mark.parametrize("value", ["", "digest", "@example.com", "digest@"])
def test_digest_sender_must_be_an_address(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("DIGEST_SENDER", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_console_base_url_drops_the_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONSOLE_BASE_URL", " https://digest.example.com/ ")

    assert make_settings().console_base_url == "https://digest.example.com"


def test_worker_settings_read_from_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAIL_IMPORT_DIR", str(tmp_path))
    monkeypatch.setenv("SYNC_INTERVAL_MINUTES", "10")
    monkeypatch.setenv("SEND_INTERVAL_MINUTES", "2")
    monkeypatch.setenv("DIGEST_SEND_TIME", "07:30")
    monkeypatch.setenv("DIGEST_WAIT_MINUTES", "45")
    monkeypatch.setenv("ALERT_RECIPIENTS", " Ops@Example.com ,, lead@example.com,ops@example.com")

    settings = make_settings()

    assert settings.mail_import_dir == tmp_path
    assert settings.sync_interval_minutes == 10
    assert settings.send_interval_minutes == 2
    assert settings.digest_send_time == time(7, 30)
    assert settings.digest_wait_minutes == 45
    assert settings.alert_recipients == ["ops@example.com", "lead@example.com"]


def test_empty_mail_import_dir_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_IMPORT_DIR", " ")

    assert make_settings().mail_import_dir is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SYNC_INTERVAL_MINUTES", "0"),
        ("CLASSIFY_INTERVAL_MINUTES", "61"),
        ("SEND_INTERVAL_MINUTES", "0"),
        ("DIGEST_SEND_TIME", "25:00"),
        ("DIGEST_SEND_TIME", "08:00+08:00"),
        ("DIGEST_WAIT_MINUTES", "0"),
        ("JOB_ALERT_AFTER_FAILURES", "0"),
        ("ALERT_RECIPIENTS", "ops"),
    ],
)
def test_invalid_worker_setting_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_retention_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BODY_RETENTION_DAYS", "30")
    monkeypatch.setenv("AUDIT_RETENTION_DAYS", "3650")

    settings = make_settings()

    assert (settings.body_retention_days, settings.audit_retention_days) == (30, 3650)


@pytest.mark.parametrize(
    ("name", "value"), [("BODY_RETENTION_DAYS", "0"), ("LOG_RETENTION_DAYS", "3651")]
)
def test_retention_is_bounded(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_session_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_TTL_HOURS", "24")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")

    settings = make_settings()

    assert settings.session_ttl_hours == 24
    assert settings.session_cookie_secure is True


@pytest.mark.parametrize("value", ["0", "721"])
def test_session_ttl_is_bounded(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("SESSION_TTL_HOURS", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_llm_settings_read_from_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", " https://api.openai.com/v1/ ")
    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("LLM_MODEL", " gpt-4o-mini ")
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "5000")
    monkeypatch.setenv("LLM_PROMPT_FILE", str(tmp_path / "prompt.toml"))

    settings = make_settings()

    assert settings.llm_base_url == "https://api.openai.com/v1"
    assert settings.llm_provider == "openai"
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "sk-secret"
    assert "sk-secret" not in repr(settings)
    assert settings.llm_model == "gpt-4o-mini"
    assert settings.llm_daily_token_limit == 5000
    assert settings.llm_prompt_file == tmp_path / "prompt.toml"


def test_batch_limits_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BATCH_SIZE", "20")
    monkeypatch.setenv("BATCH_CONCURRENCY", "4")

    settings = make_settings()

    assert settings.batch_size == 20
    assert settings.batch_concurrency == 4


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BATCH_SIZE", "0"),
        ("BATCH_SIZE", "1001"),
        ("BATCH_CONCURRENCY", "0"),
        ("BATCH_CONCURRENCY", "33"),
    ],
)
def test_batch_limits_are_bounded(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_empty_llm_api_key_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", " ")
    monkeypatch.setenv("LLM_PROMPT_FILE", "")

    settings = make_settings()

    assert settings.llm_api_key is None
    assert settings.llm_provider == "fake"
    assert settings.llm_prompt_file is None


def test_explicit_fake_stays_offline_with_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    assert make_settings().llm_provider == "openai"
    assert make_settings().llm_model == "deepseek-flash"
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    assert make_settings().llm_provider == "fake"


@pytest.mark.parametrize("name", ["MAIL_SOURCE", "EMAIL_SENDER"])
def test_gmail_requires_real_summaries_by_default(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "gmail")
    assert make_settings().llm_require_real is True


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LLM_BASE_URL", "api.deepseek.com"),
        ("CONSOLE_BASE_URL", "console.example.com"),
        ("LLM_MODEL", " "),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_RETRIES", "6"),
        ("LLM_TEMPERATURE", "2.5"),
        ("LLM_MAX_OUTPUT_TOKENS", "0"),
        ("LLM_DAILY_TOKEN_LIMIT", "0"),
    ],
)
def test_invalid_llm_setting_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_env_file_is_read(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_PROVIDER=openai\nCOMPANY_DOMAINS=example.com\nLOW_CONFIDENCE_THRESHOLD=0.8\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.llm_provider == "openai"
    assert settings.company_domains == ["example.com"]
    assert settings.low_confidence_threshold == 0.8


def test_repo_root_env_file_is_found_from_api_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api_dir = tmp_path / "apps" / "api"
    api_dir.mkdir(parents=True)
    (tmp_path / ".env").write_text("EMAIL_SENDER=gmail\n", encoding="utf-8")
    monkeypatch.chdir(api_dir)

    assert Settings().email_sender == "gmail"


def test_environment_overrides_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("AUTH_MODE=google\n", encoding="utf-8")
    monkeypatch.setenv("AUTH_MODE", "dev")

    assert Settings(_env_file=env_file).auth_mode == "dev"


def test_get_settings_is_cached() -> None:
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()
