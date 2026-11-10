"""Thread status as a state machine over the thread's events.

The status is replayed from all events in time order every time the thread changes,
so mail that arrives late or out of order lands where it belongs. Admin claims are
events too; `thread.claimed_at` keeps them across replays.
"""

from collections.abc import Collection, Iterable
from datetime import datetime
from enum import StrEnum

from app.models import Message
from app.models.enums import SenderKind, ThreadStatus


class ThreadEvent(StrEnum):
    CUSTOMER_MAIL = "customer_mail"
    # Internal mail addressed only to company or group addresses, e.g. a handover.
    INTERNAL_NOTE = "internal_note"
    # Internal mail with at least one outside recipient: the formal answer.
    INTERNAL_REPLY = "internal_reply"
    CLAIM = "claim"


_S = ThreadStatus
_E = ThreadEvent
TRANSITIONS: dict[ThreadStatus, dict[ThreadEvent, ThreadStatus]] = {
    _S.NEW: {
        _E.CUSTOMER_MAIL: _S.NEW,
        _E.INTERNAL_NOTE: _S.IN_PROGRESS,
        _E.INTERNAL_REPLY: _S.REPLIED,
        _E.CLAIM: _S.IN_PROGRESS,
    },
    _S.IN_PROGRESS: {
        _E.CUSTOMER_MAIL: _S.IN_PROGRESS,
        _E.INTERNAL_NOTE: _S.IN_PROGRESS,
        _E.INTERNAL_REPLY: _S.REPLIED,
        _E.CLAIM: _S.IN_PROGRESS,
    },
    # Nothing is pending once replied, so notes and claims do not change it.
    _S.REPLIED: {
        _E.CUSTOMER_MAIL: _S.REOPENED,
        _E.INTERNAL_NOTE: _S.REPLIED,
        _E.INTERNAL_REPLY: _S.REPLIED,
        _E.CLAIM: _S.REPLIED,
    },
    _S.REOPENED: {
        _E.CUSTOMER_MAIL: _S.REOPENED,
        _E.INTERNAL_NOTE: _S.IN_PROGRESS,
        _E.INTERNAL_REPLY: _S.REPLIED,
        _E.CLAIM: _S.IN_PROGRESS,
    },
}

# Counted as "not yet replied" by the weekly digest.
UNREPLIED = frozenset({_S.NEW, _S.IN_PROGRESS, _S.REOPENED})


def next_status(status: ThreadStatus, event: ThreadEvent) -> ThreadStatus:
    return TRANSITIONS[status][event]


def derive_status(events: Iterable[ThreadEvent]) -> ThreadStatus:
    status = ThreadStatus.NEW
    for event in events:
        status = next_status(status, event)
    return status


def is_internal_address(
    address: str, company_domains: Collection[str], group_addresses: Collection[str]
) -> bool:
    return address in group_addresses or address.rpartition("@")[2] in company_domains


def message_event(
    message: Message, company_domains: Collection[str], group_addresses: Collection[str]
) -> ThreadEvent | None:
    """The event a message contributes; excluded mail (ads, auto-replies) contributes none."""
    if message.exclusion is not None:
        return None
    if message.sender_kind != SenderKind.INTERNAL:
        return ThreadEvent.CUSTOMER_MAIL
    recipients = (*message.to_addresses, *message.cc_addresses)
    if any(not is_internal_address(a, company_domains, group_addresses) for a in recipients):
        return ThreadEvent.INTERNAL_REPLY
    return ThreadEvent.INTERNAL_NOTE


def thread_events(
    messages: Iterable[Message],
    claimed_at: datetime | None,
    company_domains: Collection[str],
    group_addresses: Collection[str],
) -> list[ThreadEvent]:
    """Events in time order; a claim sorts after mail with the same timestamp."""
    timeline: list[tuple[datetime, int, int, ThreadEvent]] = []
    for message in messages:
        event = message_event(message, company_domains, group_addresses)
        if event is not None:
            timeline.append((message.internal_date, 0, message.id, event))
    if claimed_at is not None:
        timeline.append((claimed_at, 1, 0, ThreadEvent.CLAIM))
    return [event for *_, event in sorted(timeline)]
