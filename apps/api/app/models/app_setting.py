from datetime import time
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

SETTINGS_ROW_ID = 1
RETENTION_FIELDS = (
    "body_retention_days",
    "example_retention_days",
    "eval_retention_days",
    "log_retention_days",
    "audit_retention_days",
)


class AppSetting(TimestampMixin, Base):
    """The single row of settings saved in the admin console.

    A null column means the value from the environment applies.
    """

    __tablename__ = "app_setting"
    __table_args__ = (
        CheckConstraint(f"id = {SETTINGS_ROW_ID}", name="single_row"),
        CheckConstraint(
            " AND ".join(f"({name} IS NULL OR {name} > 0)" for name in RETENTION_FIELDS),
            name="retention_positive",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    # Null inherits the installed defaults. An empty object preserves a rollback
    # to a historical snapshot that explicitly used the old classifier.
    workflows: Mapped[dict[str, Any] | None]
    # Stored lowercase.
    company_domains: Mapped[list[str] | None]
    # Local time in `TIMEZONE`.
    digest_send_time: Mapped[time | None]
    body_retention_days: Mapped[int | None]
    example_retention_days: Mapped[int | None]
    eval_retention_days: Mapped[int | None]
    log_retention_days: Mapped[int | None]
    audit_retention_days: Mapped[int | None]
    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
