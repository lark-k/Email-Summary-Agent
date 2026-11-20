"""Store fetched mail: drop digest loops, deduplicate, and attribute groups.

A message is stored once per dedup key; every copy that reached another group only
adds a `message_group` link. Re-importing the same mail changes nothing.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.connectors.base import FetchFailure, MailAttachment, NormalizedMessage
from app.core.config import DEFAULT_FORWARD_MAX_BYTES
from app.core.mail import DIGEST_HEADER
from app.models import (
    ORIGINAL_TOO_LARGE,
    MailGroup,
    Message,
    MessageAttachment,
    MessageGroup,
    in_unknown_group,
)
from app.models.enums import GroupMatch

FINGERPRINT_PREFIX = "fp:"


class IngestErrorCode(StrEnum):
    STORE_FAILED = "store_failed"


@dataclass(frozen=True, slots=True)
class ImportFailure:
    source_ref: str
    # A `FetchErrorCode` from the source or an `IngestErrorCode`.
    code: str
    detail: str


@dataclass(slots=True)
class IngestReport:
    stored: int = 0
    duplicates: int = 0
    loops_dropped: int = 0
    # Messages from this run that matched no registered group.
    unknown_group: int = 0
    failures: list[ImportFailure] = field(default_factory=list)
    # Stored or matched message ids in first-seen order, for the steps that follow.
    message_ids: list[int] = field(default_factory=list)


def dedup_key(msg: NormalizedMessage) -> str:
    """The Message-ID, or a fingerprint of the sender, date, subject and recipients.

    The body is left out because group footers make copies of one mail differ.
    """
    if msg.rfc_message_id:
        return msg.rfc_message_id
    parts = (
        msg.from_address or "",
        (msg.sent_at or msg.internal_date).isoformat(),
        msg.subject or "",
        ",".join(sorted(msg.to_addresses)),
        ",".join(sorted(msg.cc_addresses)),
    )
    return FINGERPRINT_PREFIX + hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def is_digest_loop(msg: NormalizedMessage, digest_sender: str) -> bool:
    """Our own digest coming back. A bounce from the mailer is kept so it can be linked."""
    from app.delivery.bounces import is_bounce_sender

    if is_bounce_sender(msg.from_address):
        return False
    return DIGEST_HEADER.lower() in msg.headers or msg.from_address == digest_sender.lower()


def parse_list_id(value: str) -> str | None:
    """`Sales <sales.example.com>` -> `sales.example.com`."""
    value = value.strip()
    if "<" in value and ">" in value:
        value = value[value.rfind("<") + 1 : value.rfind(">")]
    return value.strip().lower() or None


class GroupDirectory:
    """Registered groups by List-Id and address. Disabled groups still match."""

    def __init__(self, groups: Iterable[MailGroup]) -> None:
        self.by_list_id: dict[str, int] = {}
        self.by_address: dict[str, int] = {}
        for group in groups:
            if group.list_id:
                self.by_list_id[group.list_id.lower()] = group.id
            self.by_address[group.address.lower()] = group.id

    @classmethod
    def load(cls, session: Session) -> "GroupDirectory":
        from app.learning.configs import active_config

        current = active_config(session)
        if current is not None:
            return cls(MailGroup(**g) for g in current.snapshot["groups"])
        return cls(session.scalars(select(MailGroup)))

    def resolve(self, msg: NormalizedMessage) -> tuple[list[int], GroupMatch | None]:
        """List-Id first, then group addresses in To/Cc; no match means the unknown group."""
        list_ids = msg.headers.get("list-id", ())
        if list_ids:
            group_id = self.by_list_id.get(parse_list_id(list_ids[0]) or "")
            if group_id is not None:
                return [group_id], GroupMatch.LIST_ID
        recipients = dict.fromkeys((*msg.to_addresses, *msg.cc_addresses))
        group_ids = [self.by_address[a] for a in recipients if a in self.by_address]
        return (group_ids, GroupMatch.TO_CC) if group_ids else ([], None)


def ingest_messages(
    session: Session,
    items: Iterable[NormalizedMessage | FetchFailure],
    *,
    digest_sender: str,
    directory: GroupDirectory | None = None,
    max_bytes: int = DEFAULT_FORWARD_MAX_BYTES,
) -> IngestReport:
    """Store items from a `MailSource`. The caller owns the transaction."""
    directory = directory if directory is not None else GroupDirectory.load(session)
    report = IngestReport()
    touched: dict[int, None] = {}

    for item in items:
        if isinstance(item, FetchFailure):
            report.failures.append(ImportFailure(item.source_ref, item.code, item.detail))
            continue
        if is_digest_loop(item, digest_sender):
            report.loops_dropped += 1
            continue
        try:
            with session.begin_nested():
                message_id, created = _store(session, item, max_bytes)
                _link_groups(session, message_id, *directory.resolve(item))
        except SQLAlchemyError as exc:
            report.failures.append(
                ImportFailure(item.source_ref, IngestErrorCode.STORE_FAILED, _describe(exc))
            )
            continue
        if created:
            report.stored += 1
        else:
            report.duplicates += 1
        touched[message_id] = None

    report.message_ids = list(touched)
    if touched:
        report.unknown_group = (
            session.scalar(
                select(func.count())
                .select_from(Message)
                .where(Message.id.in_(report.message_ids), in_unknown_group())
            )
            or 0
        )
    return report


def _store(session: Session, msg: NormalizedMessage, max_bytes: int) -> tuple[int, bool]:
    values, attachments = message_values(msg, max_bytes)
    new_id = session.scalar(
        insert(Message)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[Message.dedup_key])
        .returning(Message.id)
    )
    if new_id is None:
        existing = session.scalar(
            select(Message.id).where(Message.dedup_key == values["dedup_key"])
        )
        assert existing is not None
        return existing, False
    for position, item in enumerate(attachments):
        session.add(
            MessageAttachment(
                message_id=new_id,
                position=position,
                filename=_clean(item.filename) or item.filename,
                content_type=item.content_type,
                content=item.content,
            )
        )
    return new_id, True


def _link_groups(
    session: Session, message_id: int, group_ids: list[int], matched_by: GroupMatch | None
) -> None:
    if not group_ids:
        return
    session.execute(
        insert(MessageGroup)
        .values(
            [
                {"message_id": message_id, "mail_group_id": g, "matched_by": matched_by}
                for g in group_ids
            ]
        )
        .on_conflict_do_nothing()
    )


def _clean(value: str | None) -> str | None:
    # PostgreSQL text cannot hold NUL characters.
    return value.replace("\x00", "") if value is not None else None


def message_values(
    msg: NormalizedMessage, max_bytes: int = DEFAULT_FORWARD_MAX_BYTES
) -> tuple[dict[str, Any], tuple[MailAttachment, ...]]:
    """Column values for a new `message` row, and the attachment bytes worth keeping.

    A raw message over `max_bytes` is not stored. The parsed text and attachment
    names still are, and `original_block` records why a forward has to fail.
    """
    gmail = msg.gmail
    raw = msg.raw_source
    attachments = msg.attachments
    block = None
    if raw is not None and len(raw) > max_bytes:
        raw = None
        attachments = ()
        block = ORIGINAL_TOO_LARGE
    return {
        "dedup_key": dedup_key(msg),
        "rfc_message_id": msg.rfc_message_id,
        "source": msg.source,
        "source_ref": msg.source_ref,
        "in_reply_to": msg.in_reply_to,
        "reference_ids": list(msg.reference_ids),
        "subject": _clean(msg.subject),
        "from_address": msg.from_address,
        "from_name": _clean(msg.from_name),
        "to_addresses": list(msg.to_addresses),
        "cc_addresses": list(msg.cc_addresses),
        "headers": {name: [_clean(v) for v in values] for name, values in msg.headers.items()},
        "sent_at": msg.sent_at,
        "internal_date": msg.internal_date,
        "body_text": _clean(msg.body_text),
        "body_html": _clean(msg.body_html),
        "attachment_names": [_clean(n) for n in msg.attachment_names],
        "raw_source": raw,
        "original_block": block,
        "gmail_message_id": gmail.message_id if gmail else None,
        "gmail_thread_id": gmail.thread_id if gmail else None,
        "gmail_history_id": gmail.history_id if gmail else None,
        "gmail_label_ids": list(gmail.label_ids) if gmail else [],
    }, attachments


def _describe(exc: SQLAlchemyError) -> str:
    # The driver message, not the statement, which would echo the mail content.
    origin = getattr(exc, "orig", None) or exc
    lines = str(origin).splitlines()
    return f"{type(origin).__name__}: {lines[0] if lines else ''}"
