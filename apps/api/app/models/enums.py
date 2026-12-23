"""Enumerations stored as codes. The UI translates them; see the error code convention."""

from enum import StrEnum

import sqlalchemy as sa


class MessageSource(StrEnum):
    FILE = "file"
    GMAIL = "gmail"


class SenderKind(StrEnum):
    CUSTOMER = "customer"
    INTERNAL = "internal"


class AssignmentSource(StrEnum):
    """How a thread was tied to its customer. Unset when the thread is unassigned."""

    MANUAL = "manual"
    EMAIL = "email"
    DOMAIN = "domain"


class GroupMatch(StrEnum):
    """How a message was attributed to a group."""

    LIST_ID = "list_id"
    TO_CC = "to_cc"
    ANNOTATION = "annotation"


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


class FilterAction(StrEnum):
    """An allow entry keeps mail out of every ad rule; a block entry marks it as an ad."""

    ALLOW = "allow"
    BLOCK = "block"


class FilterTarget(StrEnum):
    SENDER = "sender"
    # Also matches subdomains.
    DOMAIN = "domain"
    # Matched against the subject, case-insensitively; block entries only.
    KEYWORD = "keyword"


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


class UserRole(StrEnum):
    ADMIN = "admin"
    ANNOTATOR = "annotator"
    # Read-only member.
    VIEWER = "viewer"


class JobStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class CategoryCode(StrEnum):
    """Codes of the seeded `category` rows, in their sort order."""

    TECH_SUPPORT_OTHERS_DESKTOP = "tech_support_others_desktop"
    TECH_SUPPORT_OTHERS_ENTERPRISE = "tech_support_others_enterprise"
    TECH_SUPPORT_RESET = "tech_support_reset"
    TECH_SUPPORT_ACTIVATION = "tech_support_activation"
    TECH_SUPPORT_OTHERS_APP = "tech_support_others_app"
    INVOICE_EXTEND = "invoice_extend"
    INVOICE_NEW = "invoice_new"
    INQUIRY = "inquiry"
    FREE_TRIAL_NEW = "free_trial_new"
    QUOTE_EXTEND = "quote_extend"
    QUOTE_NEW = "quote_new"
    DEMO = "demo"
    UNCLASSIFIED = "unclassified"


class Signal(StrEnum):
    """Hints stored on a classification. The model gives all but `has_attachment`."""

    AWAITING_REPLY = "awaiting_reply"
    FOLLOW_UP = "follow_up"
    MENTIONS_AMOUNT = "mentions_amount"
    MENTIONS_DEADLINE = "mentions_deadline"
    HAS_ATTACHMENT = "has_attachment"


class ReviewReason(StrEnum):
    LOW_CONFIDENCE = "low_confidence"
    INVALID_OUTPUT = "invalid_output"
    # The rules kept the mail but the model says it is marketing; an admin decides.
    POSSIBLE_MARKETING = "possible_marketing"
    # A group, domain, sender or manual mark keeps the thread out of the model.
    RESTRICTED = "restricted"


class ForwardTarget(StrEnum):
    """Forward one stored message, or every message of the thread the requester can see."""

    MESSAGE = "message"
    THREAD = "thread"


class ForwardStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    REJECTED = "rejected"
    SENT = "sent"
    FAILED = "failed"


class ForwardDeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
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
