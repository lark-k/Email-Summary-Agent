"""Group stored messages into threads and tell customer mail from internal replies.

Gmail mail is threaded by `threadId`. Local imports are threaded by headers: two
messages belong together when the Message-IDs, `In-Reply-To` and `References` they
carry overlap, directly or through other messages. That handles replies arriving
before their parent and siblings whose common parent is missing. A late message that
links two existing threads merges them into the older one. Subjects are never used.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.learning.isolation import invalidate_confirmations, lock_confirmation_changes
from app.learning.merge import merge_annotations
from app.models import MailGroup, Message, Thread
from app.models.enums import SenderKind, ThreadStatus
from app.pipeline.thread_status import derive_status, thread_events


@dataclass(slots=True)
class ThreadingReport:
    # Messages that got a thread in this run.
    assigned: int = 0
    created: int = 0
    # Threads folded into an older one because a new message linked them.
    merged: int = 0
    # Threads that gained messages, in first-touched order, for the steps that follow.
    thread_ids: list[int] = field(default_factory=list)


def domain_of(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    return address.rpartition("@")[2].lower() or None


def sender_kind(address: str | None, company_domains: Collection[str]) -> SenderKind:
    """Internal when the sender domain is a company domain; subdomains must be listed.

    Mail without a usable sender counts as customer mail so it is not silently dropped.
    """
    return SenderKind.INTERNAL if domain_of(address) in company_domains else SenderKind.CUSTOMER


def header_keys(message: Message) -> list[str]:
    """The message's own dedup key plus every Message-ID it replies to."""
    keys = [message.dedup_key]
    if message.in_reply_to:
        keys.append(message.in_reply_to)
    keys.extend(message.reference_ids)
    return list(dict.fromkeys(keys))


def assign_threads(
    session: Session, message_ids: Iterable[int], *, company_domains: Sequence[str]
) -> ThreadingReport:
    """Thread the given messages that have no thread yet. The caller owns the transaction."""
    report = ThreadingReport()
    ids = list(dict.fromkeys(message_ids))
    if not ids:
        return report
    lock_confirmation_changes(session)
    pending = session.scalars(
        select(Message)
        .where(Message.id.in_(ids), Message.thread_id.is_(None))
        .order_by(Message.internal_date, Message.id)
    ).all()
    domains = frozenset(d.lower() for d in company_domains)
    for message in pending:
        if "sender_kind" not in message.locked_fields:
            message.sender_kind = sender_kind(message.from_address, domains)

    touched: dict[int, None] = {}
    by_gmail_thread: dict[str, list[Message]] = defaultdict(list)
    local: list[Message] = []
    for message in pending:
        if message.gmail_thread_id:
            by_gmail_thread[message.gmail_thread_id].append(message)
        else:
            local.append(message)

    for gmail_thread_id, members in by_gmail_thread.items():
        thread_id = _gmail_thread(session, gmail_thread_id, report)
        _attach(members, thread_id, touched, report)

    for members in _components(local):
        thread_id = _local_thread(session, members, touched, report)
        _attach(members, thread_id, touched, report)

    session.flush()
    report.thread_ids = list(touched)
    invalidate_confirmations(session, report.thread_ids, reason="input_changed")
    refresh_threads(session, report.thread_ids, company_domains=domains)
    return report


def refresh_threads(
    session: Session, thread_ids: Collection[int], *, company_domains: Collection[str]
) -> None:
    """Recompute subject, timestamps and status from the thread's messages and claim.

    Excluded messages still count as thread activity but not as customer mail, so an
    ad or auto-reply never moves `last_customer_message_at` or reopens a thread.
    """
    if not thread_ids:
        return
    session.flush()
    domains = frozenset(d.lower() for d in company_domains)
    group_addresses = frozenset(session.scalars(select(MailGroup.address)))
    messages: dict[int, list[Message]] = defaultdict(list)
    rows = session.scalars(
        select(Message)
        .where(Message.thread_id.in_(thread_ids))
        .options(selectinload(Message.exclusion))
        .order_by(Message.internal_date, Message.id)
        # Exclusions may have been written with plain inserts since the last load.
        .execution_options(populate_existing=True)
    )
    for message in rows:
        assert message.thread_id is not None
        messages[message.thread_id].append(message)

    for thread in session.scalars(select(Thread).where(Thread.id.in_(thread_ids))):
        members = messages.get(thread.id, [])
        if not members:
            continue
        thread.subject = next((m.subject for m in members if m.subject), None)
        thread.first_message_at = members[0].internal_date
        thread.last_message_at = members[-1].internal_date
        customer = [
            m for m in members if m.sender_kind == SenderKind.CUSTOMER and m.exclusion is None
        ]
        thread.last_customer_message_at = customer[-1].internal_date if customer else None
        thread.status = derive_status(
            thread_events(members, thread.claimed_at, domains, group_addresses)
        )
    session.flush()


def claim_thread(
    session: Session,
    thread: Thread,
    *,
    company_domains: Collection[str],
    at: datetime | None = None,
) -> ThreadStatus:
    """Record an admin claim and replay the status. A later claim replaces an earlier one."""
    thread.claimed_at = (at or datetime.now(UTC)).astimezone(UTC)
    refresh_threads(session, [thread.id], company_domains=company_domains)
    return thread.status


def _attach(
    members: list[Message], thread_id: int, touched: dict[int, None], report: ThreadingReport
) -> None:
    for message in members:
        message.thread_id = thread_id
    report.assigned += len(members)
    touched[thread_id] = None


def _components(messages: list[Message]) -> list[list[Message]]:
    """Split a batch into groups whose header keys connect, keeping time order."""
    parent = list(range(len(messages)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[str, int] = {}
    for i, message in enumerate(messages):
        for key in header_keys(message):
            j = owner.setdefault(key, i)
            root_i, root_j = find(i), find(j)
            if root_i != root_j:
                parent[max(root_i, root_j)] = min(root_i, root_j)

    groups: dict[int, list[Message]] = defaultdict(list)
    for i, message in enumerate(messages):
        groups[find(i)].append(message)
    return list(groups.values())


def _gmail_thread(session: Session, gmail_thread_id: str, report: ThreadingReport) -> int:
    new_id = session.scalar(
        insert(Thread)
        .values(gmail_thread_id=gmail_thread_id)
        .on_conflict_do_nothing(index_elements=[Thread.gmail_thread_id])
        .returning(Thread.id)
    )
    if new_id is not None:
        report.created += 1
        return new_id
    existing = session.scalar(select(Thread.id).where(Thread.gmail_thread_id == gmail_thread_id))
    assert existing is not None
    return existing


def _local_thread(
    session: Session, members: list[Message], touched: dict[int, None], report: ThreadingReport
) -> int:
    keys = list(dict.fromkeys(k for m in members for k in header_keys(m)))
    # `dedup_key` equals the Message-ID whenever one exists, and it is indexed.
    related = sorted(
        session.scalars(
            select(Message.thread_id)
            .distinct()
            .where(
                Message.thread_id.is_not(None),
                Message.gmail_thread_id.is_(None),
                or_(
                    Message.dedup_key.in_(keys),
                    Message.in_reply_to.in_(keys),
                    Message.reference_ids.overlap(keys),
                ),
            )
        )
    )
    if not related:
        thread = Thread()
        session.add(thread)
        session.flush()
        report.created += 1
        return thread.id

    target, *others = related
    if others:
        # Serialize merging with classification and annotation changes on either thread.
        list(
            session.scalars(
                select(Thread).where(Thread.id.in_(related)).order_by(Thread.id).with_for_update()
            )
        )
        latest_claim = session.scalar(
            select(func.max(Thread.claimed_at)).where(Thread.id.in_(related))
        )
        session.get_one(Thread, target).claimed_at = latest_claim
        session.execute(
            update(Message).where(Message.thread_id.in_(others)).values(thread_id=target)
        )
        merge_annotations(session, target, others)
        session.execute(delete(Thread).where(Thread.id.in_(others)))
        for other in others:
            touched.pop(other, None)
        report.merged += len(others)
    return target
