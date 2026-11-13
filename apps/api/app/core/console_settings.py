"""Settings an admin can change in the console, over the defaults from the environment.

A value saved in the `app_setting` row wins; a field never saved, or reset, uses the
environment. Console readers show the working copy. Processing reads company domains
from the active snapshot; operational send-time and retention settings remain live.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AppSetting
from app.models.app_setting import RETENTION_FIELDS, SETTINGS_ROW_ID

FIELDS = ("company_domains", "digest_send_time", *RETENTION_FIELDS)


@dataclass(frozen=True, slots=True)
class ConsoleSettings:
    company_domains: tuple[str, ...]
    digest_send_time: time
    body_retention_days: int
    example_retention_days: int
    eval_retention_days: int
    log_retention_days: int
    audit_retention_days: int
    # Fields saved in the console; the others come from the environment.
    saved: frozenset[str] = field(default=frozenset())

    @classmethod
    def from_settings(cls, settings: Settings) -> "ConsoleSettings":
        values: dict[str, Any] = {name: getattr(settings, name) for name in FIELDS}
        values["company_domains"] = tuple(values["company_domains"])
        return cls(**values)


def load_console_settings(session: Session, settings: Settings) -> ConsoleSettings:
    defaults = ConsoleSettings.from_settings(settings)
    row = session.get(AppSetting, SETTINGS_ROW_ID, populate_existing=True)
    if row is None:
        return defaults
    saved = {name: getattr(row, name) for name in FIELDS if getattr(row, name) is not None}
    if "company_domains" in saved:
        saved["company_domains"] = tuple(saved["company_domains"])
    return replace(defaults, **saved, saved=frozenset(saved))


def load_company_domains(session: Session, default: Sequence[str]) -> tuple[str, ...]:
    """The saved company domains, else `default` from the environment."""
    from app.learning.configs import active_config

    current = active_config(session)
    if current is not None:
        return tuple(current.snapshot["company_domains"])
    saved = session.scalar(
        select(AppSetting.company_domains).where(AppSetting.id == SETTINGS_ROW_ID)
    )
    return tuple(saved if saved is not None else default)


def load_send_time(session: Session, default: time) -> time:
    """The saved digest send time, else `default` from the environment."""
    saved = session.scalar(
        select(AppSetting.digest_send_time).where(AppSetting.id == SETTINGS_ROW_ID)
    )
    return saved if saved is not None else default
