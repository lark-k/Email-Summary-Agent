"""Operational measures and annotation exports. These are not the release gate.

The weekly correction rate is corrected classified threads divided by threads whose
result first became visible that week. The review rate and the low-confidence share use
that same visible set as the denominator. A week is Monday to Monday in the configured
time zone.
"""

import json
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.digest.periods import business_date, weekly_window
from app.learning.annotations import conflict
from app.learning.isolation import held_out_threads
from app.learning.restrictions import Restrictions
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AnnotationDecision,
    Classification,
    DatasetGroup,
    Message,
    Thread,
)
from app.models.enums import SenderKind

logger = structlog.get_logger(__name__)


def week_containing(moment: datetime, tz: ZoneInfo) -> date:
    today = business_date(moment, tz)
    return today - timedelta(days=today.weekday())


def operation_metrics(
    session: Session,
    week: date,
    *,
    tz: ZoneInfo,
    review_ids: set[int],
    low_confidence_ids: set[int],
) -> dict[str, object]:
    """Counts and rates for one Monday-start week. Rates are null when nothing became visible."""
    if week.weekday() != 0:
        raise conflict("week_not_monday")
    start, end = weekly_window(week, tz)
    visible = set(
        session.scalars(
            select(Classification.thread_id).where(
                Classification.created_at >= start,
                Classification.created_at < end,
            )
        )
    )
    classified = select(Classification.thread_id)
    corrected = set(
        session.scalars(
            select(Annotation.thread_id)
            .where(
                Annotation.created_at >= start,
                Annotation.created_at < end,
                Annotation.status != "revoked",
                Annotation.action == "correct",
                Annotation.field != "business_label",
                Annotation.thread_id.in_(classified),
            )
            .distinct()
        )
    )
    low = visible & low_confidence_ids
    in_review = visible & review_ids
    total = len(visible)
    return {
        "week_start": week,
        "week_end": end.astimezone(tz).date(),
        "visible": total,
        "corrected": len(corrected),
        "in_review": len(in_review),
        "low_confidence": len(low),
        "correction_rate": _rate(len(corrected), total),
        "review_rate": _rate(len(in_review), total),
        "low_confidence_share": _rate(len(low), total),
    }


def annotation_jsonl(session: Session) -> str:
    """Only confirmed training rows may leave through the training export."""
    rows = session.execute(
        select(Annotation, DatasetGroup)
        .select_from(Annotation)
        .join(AnnotationConfirmation, AnnotationConfirmation.annotation_id == Annotation.id)
        .join(DatasetGroup, DatasetGroup.id == AnnotationConfirmation.group_id)
        .where(
            Annotation.status == "active",
            Annotation.id.in_(select(AnnotationDecision.annotation_id)),
            Annotation.confirmation_status == "confirmed",
            Annotation.purpose == "train",
            AnnotationConfirmation.active,
            DatasetGroup.purpose == "train",
            Annotation.thread_id.not_in(held_out_threads()),
        )
        .order_by(Annotation.id)
    ).all()
    if not rows:
        return ""
    thread_ids = {row.thread_id for row, _group in rows}
    threads = {
        thread.id: thread
        for thread in session.scalars(
            select(Thread)
            .where(Thread.id.in_(thread_ids))
            .options(
                selectinload(Thread.messages).selectinload(Message.exclusion),
                selectinload(Thread.messages).selectinload(Message.group_links),
                selectinload(Thread.classification).selectinload(Classification.category),
            )
        )
    }
    restrictions = Restrictions.load(session)
    lines = [
        json.dumps(_export_row(row, threads[row.thread_id], group), ensure_ascii=False)
        for row, group in rows
        if row.thread_id in threads and not restrictions.blocks(threads[row.thread_id])
    ]
    return "".join(line + "\n" for line in lines)


def export_parsing_case(session: Session, annotation_id: int, directory: Path) -> str:
    """Write one parsing annotation as `<name>.eml` plus `<name>.expected.json`."""
    annotation = session.get(Annotation, annotation_id)
    if annotation is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.NOT_FOUND, 404)
    if (
        annotation.status != "active"
        or not session.scalar(
            select(AnnotationDecision.id).where(AnnotationDecision.annotation_id == annotation.id)
        )
        or annotation.stage != "parsing"
        or annotation.field != "cleaned_body"
        or not isinstance(annotation.new_value, str)
    ):
        raise conflict("parsing_annotation_required")
    if annotation.message_id is None:
        raise conflict("parsing_annotation_required")
    message = session.get(Message, annotation.message_id)
    if message is None:
        raise conflict("parsing_annotation_required")
    name = f"annotation-{annotation.id}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.eml").write_bytes(_raw_message(message))
    expected = {
        "note": annotation.reason.strip()
        or f"Cleaning result corrected by annotation {annotation.id}.",
        "text": annotation.new_value,
        "signature": message.signature,
        "attachments": list(message.attachment_names),
    }
    (directory / f"{name}.expected.json").write_text(
        json.dumps(expected, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    logger.info("parsing_case_exported", annotation_id=annotation.id, name=name)
    return name


def _rate(part: int, whole: int) -> float | None:
    if whole == 0:
        return None
    return round(part / whole, 4)


def _export_row(row: Annotation, thread: Thread | None, group: DatasetGroup) -> dict[str, object]:
    classification = thread.classification if thread is not None else None
    category = (
        classification.category.code
        if classification is not None and classification.category
        else None
    )
    customer = []
    if thread is not None:
        customer = [
            message.cleaned_body or ""
            for message in sorted(thread.messages, key=lambda item: (item.internal_date, item.id))
            if message.sender_kind == SenderKind.CUSTOMER
            and message.cleaned_body
            and message.exclusion is None
            and message.bodies_expired_at is None
        ]
    return {
        **(
            {
                "is_license": row.is_license,
                "license_label": row.license_label,
                "platform_label": row.platform_label,
                "subtype": row.subtype,
            }
            if row.is_license is not None
            else {}
        ),
        "group": group.id,
        "fold": group.fold,
        "annotation_id": row.id,
        "thread_id": row.thread_id,
        "message_id": row.message_id,
        "stage": row.stage,
        "field": row.field,
        "action": row.action,
        "old_value": row.old_value,
        "new_value": row.new_value,
        "reason": row.reason,
        "created_at": row.created_at.isoformat(),
        "subject": thread.subject if thread is not None else None,
        "text": "\n\n".join(customer),
        "category": row.platform_label if row.is_license is not None else category,
    }


def _raw_message(message: Message) -> bytes:
    """A message the parsing cases can read. The stored bodies are the original text."""
    mail = EmailMessage()
    address = message.from_address or "unknown@unknown"
    mail["From"] = f"{message.from_name} <{address}>" if message.from_name else address
    if message.to_addresses:
        mail["To"] = ", ".join(message.to_addresses)
    if message.subject:
        mail["Subject"] = message.subject
    mail["Date"] = format_datetime(message.internal_date)
    if message.rfc_message_id:
        mail["Message-ID"] = message.rfc_message_id
    if message.body_html:
        mail.set_content(message.body_text or "")
        mail.add_alternative(message.body_html, subtype="html")
    else:
        mail.set_content(message.body_text or "")
    for name in message.attachment_names:
        mail.add_attachment(b"", maintype="application", subtype="octet-stream", filename=name)
    return mail.as_bytes()
