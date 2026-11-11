"""Late additions: customer mail synced after the digest of its own period was finalized.

Late mail of a rule goes into the rule's next digest, once. Mail counts as late when a
digest of the rule covering its business time was finalized before the mail was stored,
and it was stored after the rule's last finalization before the period. Mail of periods
that never had a digest, such as history older than the first issue, is never late.

Finalization captures its time before reading the mail, and runs after the sync of the
same worker, never concurrently with it.
"""

from datetime import datetime

from sqlalchemy import func, select

from app.digest.content import DigestItem, DigestQuery, item_order
from app.models import Digest, Message
from app.models.enums import DigestPeriod, DigestStatus, SenderKind


def late_items(
    query: DigestQuery, rule_id: int, period: DigestPeriod, start: datetime
) -> tuple[DigestItem, ...]:
    """Late threads for the rule's digest of the period starting at `start`."""
    issued = (
        Digest.recipient_rule_id == rule_id,
        Digest.period == period,
        Digest.status != DigestStatus.DRAFT,
    )
    last_finalized = query.session.scalar(
        select(func.max(Digest.finalized_at)).where(*issued, Digest.period_end <= start)
    )
    if last_finalized is None:
        return ()

    covered = (
        select(Digest.id)
        .where(
            *issued,
            Digest.period_start <= Message.internal_date,
            Digest.period_end > Message.internal_date,
        )
        .exists()
    )
    mail = select(Message.thread_id, func.max(Message.internal_date)).where(
        Message.created_at > last_finalized,
        Message.internal_date < start,
        Message.thread_id.is_not(None),
        Message.sender_kind == SenderKind.CUSTOMER,
        ~Message.exclusion.has(),
        covered,
    )
    mail = query.in_group(mail).group_by(Message.thread_id)
    latest = {thread_id: last for thread_id, last in query.session.execute(mail)}

    items = []
    for thread in query.threads(latest):
        placement = query.place(thread)
        if placement is not None:
            items.append(query.item(thread, placement, latest[thread.id]))
    return tuple(sorted(items, key=item_order))
