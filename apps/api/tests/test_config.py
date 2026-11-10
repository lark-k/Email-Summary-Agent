from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings

ENV_VARS = (
    "MAIL_SOURCE",
    "LLM_PROVIDER",
    "EMAIL_SENDER",
    "AUTH_MODE",
    "DATABASE_URL",
    "COMPANY_DOMAINS",
    "TIMEZONE",
    "LOW_CONFIDENCE_THRESHOLD",
    "DIGEST_SENDER",
    "ALLOWED_DOMAINS",
    "ALLOWED_SENDERS",
    "BLOCKED_DOMAINS",
    "BLOCKED_SENDERS",
    "BLOCKED_KEYWORDS",
    "CLEANING_RULES_FILE",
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
    assert settings.email_sender == "file"
    assert settings.auth_mode == "dev"
    assert settings.database_url == (
        "postgresql+psycopg://email_digest:email_digest@127.0.0.1:5432/email_digest"
    )
    assert settings.company_domains == []
    assert settings.timezone == "Asia/Shanghai"
    assert settings.tz == ZoneInfo("Asia/Shanghai")
    assert settings.low_confidence_threshold == 0.70
    assert settings.digest_sender == "digest-agent@example.com"
    assert settings.allowed_domains == settings.blocked_domains == []
    assert settings.allowed_senders == settings.blocked_senders == []
    assert settings.blocked_keywords == []
    assert settings.cleaning_rules_file is None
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


def test_digest_sender_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIGEST_SENDER", " Digest@Example.COM ")

    assert make_settings().digest_sender == "digest@example.com"


@pytest.mark.parametrize("value", ["", "digest", "@example.com", "digest@"])
def test_digest_sender_must_be_an_address(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("DIGEST_SENDER", value)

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
