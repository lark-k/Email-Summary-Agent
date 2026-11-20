"""Digest issues: each rule's digest of a period is finalized once and delivered once.

`draft -> finalized -> sent | failed`. A finalized digest never changes, which a database
trigger enforces. Issuing a period again keeps its finalized digests; sending again only
retries deliveries that have not gone out, reusing their rows. Only a new revision sends a
period again. A digest with nothing to deliver, because the rule skips empty digests, is
finalized without deliveries and counts as sent.

Delivery is at least once: a crash between handing a message over and recording it sends
that message again on the next attempt.
"""

from collections.abc import Callable, Collection
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import structlog
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import session_scope
from app.delivery import EmailSender, OutgoingEmail, SendError, SendResult
from app.digest.daily import DailyDigestContent
from app.digest.render import render_digest
from app.digest.rules import Content, RuleDigest, daily_rule_digests, weekly_rule_digests
from app.digest.weekly import WeeklyDigestContent
from app.learning.configs import ensure_active
from app.models import Delivery, Digest
from app.models.enums import DeliveryStatus, DigestPeriod, DigestStatus

logger = structlog.get_logger(__name__)

# The first attempt and three retries.
MAX_ATTEMPTS = 4
DELIVERY_FAILED = "delivery_failed"
INVALID_RECIPIENT = "invalid_recipient"
UNEXPECTED_ERROR = "unexpected_error"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def retry_delay(attempts: int) -> timedelta:
    """Wait after the `attempts`-th failed attempt: 2, 4, then 8 minutes."""
    return timedelta(minutes=2**attempts)


def load_content(digest: Digest) -> Content:
    if digest.content is None:
        raise ValueError(f"digest {digest.id} has no content yet")
    if digest.period == DigestPeriod.DAILY:
        return DailyDigestContent.model_validate(digest.content)
    return WeeklyDigestContent.model_validate(digest.content)


def latest_digest(session: Session, rule_id: int, start: datetime, end: datetime) -> Digest | None:
    return session.scalar(
        select(Digest)
        .where(
            Digest.recipient_rule_id == rule_id,
            Digest.period_start == start,
            Digest.period_end == end,
        )
        .order_by(Digest.revision.desc())
        .limit(1)
    )


def issue_digests(
    session: Session,
    period: DigestPeriod,
    day: date,
    *,
    tz: ZoneInfo,
    console_url: str,
    now: datetime,
    rule_ids: Collection[int] | None = None,
    settings: Settings | None = None,
) -> list[Digest]:
    """Finalize the period's digest of every enabled rule; `day` is the Monday for weekly.

    The latest revision is finalized when it is new or still a draft and kept otherwise.
    `now` is the finalization time and must be taken before this reads any mail.
    """
    current = ensure_active(session, settings or Settings())
    build = daily_rule_digests if period == DigestPeriod.DAILY else weekly_rule_digests
    digests: list[Digest] = []
    finalized: list[Digest] = []
    for rule_digest in build(session, day, tz=tz, rule_ids=rule_ids):
        content = rule_digest.content
        digest = latest_digest(
            session, rule_digest.rule_id, content.period_start, content.period_end
        )
        if digest is None:
            digest = Digest(
                recipient_rule_id=rule_digest.rule_id,
                period=period,
                period_start=content.period_start,
                period_end=content.period_end,
                revision=1,
                status=DigestStatus.DRAFT,
                language=rule_digest.language,
            )
            session.add(digest)
        if digest.status == DigestStatus.DRAFT:
            digest.effective_config_id = current.id
            digest.effective_config_hash = current.content_hash
            _finalize(digest, rule_digest, console_url=console_url, now=now)
            finalized.append(digest)
        digests.append(digest)
    session.flush()
    for digest in finalized:
        logger.info(
            "digest_finalized",
            digest_id=digest.id,
            rule_id=digest.recipient_rule_id,
            revision=digest.revision,
            status=digest.status.value,
            deliveries=len(digest.deliveries),
        )
    return digests


def _finalize(digest: Digest, rule_digest: RuleDigest, *, console_url: str, now: datetime) -> None:
    rendered = render_digest(rule_digest.content, rule_digest.language, console_url=console_url)
    digest.language = rule_digest.language
    digest.rule_snapshot = rule_digest.snapshot
    digest.content = rule_digest.content.model_dump(mode="json")
    digest.subject = rendered.subject
    digest.body_html = rendered.html
    digest.body_text = rendered.text
    digest.finalized_at = now
    if rule_digest.send and rule_digest.recipients:
        digest.status = DigestStatus.FINALIZED
        digest.deliveries = [Delivery(recipient=r) for r in rule_digest.recipients]
    else:
        digest.status = DigestStatus.SENT
        digest.sent_at = now


def new_revision(session: Session, digest: Digest) -> Digest:
    """A draft of the next revision of the same period, for sending it again."""
    if digest.status == DigestStatus.DRAFT:
        raise ValueError(f"digest {digest.id} is still a draft")
    latest = latest_digest(
        session, digest.recipient_rule_id, digest.period_start, digest.period_end
    )
    if latest is not digest:
        raise ValueError(f"digest {digest.id} is not the latest revision")
    draft = Digest(
        recipient_rule_id=digest.recipient_rule_id,
        period=digest.period,
        period_start=digest.period_start,
        period_end=digest.period_end,
        revision=digest.revision + 1,
        status=DigestStatus.DRAFT,
        language=digest.language,
    )
    session.add(draft)
    session.flush()
    return draft


def send_pending(
    factory: sessionmaker[Session],
    sender: EmailSender,
    *,
    sender_address: str,
    clock: Callable[[], datetime] = _utcnow,
) -> dict[int, DigestStatus]:
    """Attempt every due delivery of every finalized digest; digest id -> its status after."""
    with session_scope(factory) as session:
        ids = session.scalars(
            select(Digest.id).where(Digest.status == DigestStatus.FINALIZED).order_by(Digest.id)
        ).all()
    return {
        digest_id: send_digest(
            factory, digest_id, sender, sender_address=sender_address, clock=clock
        )
        for digest_id in ids
    }


def send_digest(
    factory: sessionmaker[Session],
    digest_id: int,
    sender: EmailSender,
    *,
    sender_address: str,
    clock: Callable[[], datetime] = _utcnow,
) -> DigestStatus:
    """Attempt the due deliveries of one digest, each committed on its own."""
    with session_scope(factory) as session:
        ids = session.scalars(
            select(Delivery.id)
            .where(
                Delivery.digest_id == digest_id,
                Delivery.status.not_in((DeliveryStatus.SENT, DeliveryStatus.BOUNCED)),
                Delivery.attempts < MAX_ATTEMPTS,
            )
            .order_by(Delivery.id)
        ).all()
    for delivery_id in ids:
        with session_scope(factory) as session:
            _attempt(session, delivery_id, sender, sender_address, clock())
    with session_scope(factory) as session:
        return _settle(session, digest_id)


def _attempt(
    session: Session, delivery_id: int, sender: EmailSender, sender_address: str, now: datetime
) -> None:
    delivery = session.get_one(Delivery, delivery_id, with_for_update=True)
    digest = delivery.digest
    if (
        digest.status != DigestStatus.FINALIZED
        or delivery.status in (DeliveryStatus.SENT, DeliveryStatus.BOUNCED)
        or delivery.attempts >= MAX_ATTEMPTS
    ):
        return
    if delivery.status == DeliveryStatus.FAILED and now < delivery.updated_at + retry_delay(
        delivery.attempts
    ):
        return

    delivery.attempts += 1
    result: SendResult | None = None
    error: SendError | None = None
    try:
        email = OutgoingEmail(
            reference=f"digest-{digest.id}-r{digest.revision}",
            sender=sender_address,
            recipient=delivery.recipient,
            subject=digest.subject or "",
            html=digest.body_html or "",
            text=digest.body_text or "",
        )
        result = sender.send(email)
    except ValidationError:
        error = SendError(INVALID_RECIPIENT, retryable=False)
    except SendError as exc:
        error = exc
    except Exception as exc:
        error = SendError(UNEXPECTED_ERROR, type(exc).__name__)

    if result is not None:
        delivery.status = DeliveryStatus.SENT
        delivery.provider_message_id = result.provider_message_id
        delivery.sent_at = now
        delivery.error_code = delivery.error_detail = None
    elif error is not None:
        delivery.status = DeliveryStatus.FAILED
        delivery.error_code = error.code
        delivery.error_detail = error.detail or None
        if not error.retryable:
            delivery.attempts = MAX_ATTEMPTS
    logger.info(
        "delivery_attempted",
        digest_id=digest.id,
        delivery_id=delivery.id,
        status=delivery.status.value,
        attempts=delivery.attempts,
        error_code=delivery.error_code,
    )


def _settle(session: Session, digest_id: int) -> DigestStatus:
    """Sent once every delivery went out; failed once the rest ran out of attempts."""
    digest = session.get_one(Digest, digest_id, with_for_update=True)
    if digest.status != DigestStatus.FINALIZED:
        return digest.status
    deliveries = digest.deliveries
    unsent = [d for d in deliveries if d.status != DeliveryStatus.SENT]
    if not unsent:
        digest.status = DigestStatus.SENT
        digest.sent_at = max(
            (d.sent_at for d in deliveries if d.sent_at is not None), default=digest.finalized_at
        )
    elif all(d.attempts >= MAX_ATTEMPTS for d in unsent):
        digest.status = DigestStatus.FAILED
        digest.error_code = DELIVERY_FAILED
    return digest.status
