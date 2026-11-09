"""Application settings loaded from environment variables and `.env`."""

from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

MailSourceKind = Literal["file", "gmail"]
LLMProviderKind = Literal["fake", "openai"]
EmailSenderKind = Literal["file", "gmail"]
AuthModeKind = Literal["dev", "google"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]


class Settings(BaseSettings):
    # The repository-root `.env` is found from both the repo root and `apps/api`.
    model_config = SettingsConfigDict(
        env_file=("../../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mail_source: MailSourceKind = "file"
    llm_provider: LLMProviderKind = "fake"
    email_sender: EmailSenderKind = "file"
    auth_mode: AuthModeKind = "dev"

    database_url: str = "postgresql+psycopg://email_digest:email_digest@127.0.0.1:5432/email_digest"

    # Comma-separated in the environment, e.g. `COMPANY_DOMAINS=example.com,example.cn`.
    company_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    timezone: str = "Asia/Shanghai"
    low_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    # Fixed From address of sent digests; incoming mail from it is dropped as a loop.
    digest_sender: str = "digest-agent@example.com"

    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("company_domains", mode="before")
    @classmethod
    def _split_domains(cls, value: object) -> object:
        if isinstance(value, str):
            return value.split(",")
        return value

    @field_validator("company_domains")
    @classmethod
    def _normalize_domains(cls, value: list[str]) -> list[str]:
        domains: list[str] = []
        for raw in value:
            domain = raw.strip().lstrip("@").lower()
            if domain and domain not in domains:
                domains.append(domain)
        return domains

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
