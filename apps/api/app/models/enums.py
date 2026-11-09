"""Enumerations stored as codes. The UI translates them; see the error code convention."""

from enum import StrEnum

import sqlalchemy as sa


class MessageSource(StrEnum):
    FILE = "file"
    GMAIL = "gmail"


class SenderKind(StrEnum):
    CUSTOMER = "customer"
    INTERNAL = "internal"


class GroupMatch(StrEnum):
    """How a message was attributed to a group."""

    LIST_ID = "list_id"
    TO_CC = "to_cc"


class ThreadStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    REPLIED = "replied"
    REOPENED = "reopened"


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ExclusionKind(StrEnum):
    MARKETING = "marketing"
    SYSTEM_NOTIFICATION = "system_notification"


class DigestPeriod(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


class DigestLanguage(StrEnum):
    """Matches the console locale file names."""

    EN = "en"
    ZH_CN = "zh-CN"


class DigestStatus(StrEnum):
    DRAFT = "draft"
    FINALIZED = "finalized"
    SENT = "sent"
    FAILED = "failed"


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    BOUNCED = "bounced"


class JobStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ResultSource(StrEnum):
    """What produced a stored result."""

    LIVE = "live"
    REPROCESS = "reprocess"
    ANNOTATION_OVERRIDE = "annotation_override"


def enum_type(enum_cls: type[StrEnum], name: str) -> sa.Enum:
    """VARCHAR plus a CHECK constraint, so adding a value later is a simple migration."""
    return sa.Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )
