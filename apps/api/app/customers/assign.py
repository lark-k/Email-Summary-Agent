"""Choose at most one customer for a thread.

Manual assignment wins, then one exact sender mailbox, then one sender domain.
A free-mail domain never matches. When the same kind of rule names two customers,
the thread stays unassigned and is marked for confirmation. A model name is not a rule.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.customers.rules import FREE_MAIL_DOMAINS
from app.models import CustomerDomain, CustomerEmail, Exclusion, Thread
from app.models.enums import AssignmentSource, SenderKind
from app.pipeline.filters import matching_domain

_EMAIL = 1
_DOMAIN = 2


@dataclass(frozen=True, slots=True)
class Rules:
    """Mailbox and domain rules currently stored. A value is a customer id."""

    emails: Mapping[str, int]
    domains: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class Decision:
    customer_id: int | None
    source: AssignmentSource | None
    conflict: bool
    candidates: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Reassignment:
    thread_id: int
    subject: str | None
    before: Decision
    after: Decision


@dataclass(slots=True)
class CustomerAssignReport:
    assigned: int = 0
    unassigned: int = 0
    conflicts: int = 0
    kept: int = 0

    def counts(self) -> dict[str, int]:
        return {
            "assigned": self.assigned,
            "unassigned": self.unassigned,
            "conflicts": self.conflicts,
            "kept": self.kept,
        }


UNASSIGNED = Decision(None, None, False, ())


def load_rules(session: Session) -> Rules:
    emails = dict(session.execute(select(CustomerEmail.email, CustomerEmail.customer_id)).all())
    domains = tuple(
        session.execute(select(CustomerDomain.domain, CustomerDomain.customer_id)).all()
    )
    return Rules(emails, domains)


def with_customer(
    rules: Rules, customer_id: int, domains: Sequence[str], emails: Sequence[str]
) -> Rules:
    """Rules as they would stand after replacing one customer's domains and mailboxes."""
    kept_emails = {email: owner for email, owner in rules.emails.items() if owner != customer_id}
    kept_domains = tuple((domain, owner) for domain, owner in rules.domains if owner != customer_id)
    kept_emails.update(dict.fromkeys(emails, customer_id))
    return Rules(kept_emails, kept_domains + tuple((domain, customer_id) for domain in domains))


def decide(addresses: Sequence[str | None], rules: Rules) -> Decision:
    """The customer those external senders point at, or a conflict, or nobody.

    A mailbox match outranks a domain match. A sender whose domain hits two customers
    disagrees with every other domain match. A mailbox match ignores that lower tie.
    """
    found: list[tuple[int, int]] = []
    domain_conflicts: list[int] = []
    for address in addresses:
        kind, customers = _sender(address, rules)
        if kind is None:
            continue
        if kind == "conflict":
            domain_conflicts.extend(customers)
        else:
            found.append((kind, customers[0]))
    if domain_conflicts and not any(rank == _EMAIL for rank, _ in found):
        chosen = set(domain_conflicts)
        chosen.update(customer_id for rank, customer_id in found if rank == _DOMAIN)
        return Decision(None, None, True, tuple(sorted(chosen)))
    if not found:
        return UNASSIGNED
    best = min(rank for rank, _ in found)
    chosen = sorted({customer_id for rank, customer_id in found if rank == best})
    if len(chosen) != 1:
        return Decision(None, None, True, tuple(chosen))
    source = AssignmentSource.EMAIL if best == _EMAIL else AssignmentSource.DOMAIN
    return Decision(chosen[0], source, False, ())


def assign_customers(session: Session, thread_ids: Sequence[int]) -> CustomerAssignReport:
    """Apply the current rules to these threads. A manual choice is left as it is."""
    report = CustomerAssignReport()
    ids = list(dict.fromkeys(thread_ids))
    if not ids:
        return report
    rules = load_rules(session)
    threads = _threads(session, ids)
    addresses = _addresses(session, threads)
    for thread in threads:
        if thread.assignment_source == AssignmentSource.MANUAL:
            report.kept += 1
            continue
        decision = decide(addresses[thread.id], rules)
        _write(thread, decision)
        if decision.conflict:
            report.conflicts += 1
        elif decision.customer_id is None:
            report.unassigned += 1
        else:
            report.assigned += 1
    session.flush()
    return report


def preview(session: Session, customer_id: int, rules: Rules) -> list[Reassignment]:
    """Stored assignments that would change under `rules` and involve `customer_id`.

    Manual assignments stay out of the list. Nothing is written.
    """
    threads = _threads(session, None)
    addresses = _addresses(session, threads)
    changes: list[Reassignment] = []
    for thread in threads:
        if thread.assignment_source == AssignmentSource.MANUAL:
            continue
        after = decide(addresses[thread.id], rules)
        before = _stored(thread)
        if before == after:
            continue
        involved = {before.customer_id, after.customer_id, *before.candidates, *after.candidates}
        if customer_id not in involved:
            continue
        changes.append(Reassignment(thread.id, thread.subject, before, after))
    changes.sort(key=lambda change: change.thread_id)
    return changes


def apply(session: Session, changes: Sequence[Reassignment]) -> None:
    """Store the proposed side of each change."""
    if not changes:
        return
    threads = {thread.id: thread for thread in _threads(session, [c.thread_id for c in changes])}
    for change in changes:
        _write(threads[change.thread_id], change.after)
    session.flush()


def _sender(address: str | None, rules: Rules) -> tuple[int | str | None, list[int]]:
    """`(precedence, [customer])` or `("conflict", customers)` or `(None, [])`."""
    if not address or "@" not in address:
        return None, []
    email = address.lower()
    owner = rules.emails.get(email)
    if owner is not None:
        return _EMAIL, [owner]
    domain = email.rpartition("@")[2]
    if matching_domain(domain, FREE_MAIL_DOMAINS):
        return None, []
    matched = sorted(
        {
            customer_id
            for listed, customer_id in rules.domains
            if domain == listed or domain.endswith("." + listed)
        }
    )
    if len(matched) > 1:
        return "conflict", matched
    if len(matched) == 1:
        return _DOMAIN, matched
    return None, []


def _stored(thread: Thread) -> Decision:
    return Decision(
        thread.customer_id,
        thread.assignment_source,
        thread.assignment_conflict,
        tuple(sorted(thread.assignment_candidates or [])),
    )


def _write(thread: Thread, decision: Decision) -> None:
    thread.customer_id = decision.customer_id
    thread.assignment_source = decision.source
    thread.assignment_conflict = decision.conflict
    thread.assignment_candidates = list(decision.candidates)


def _threads(session: Session, ids: Sequence[int] | None) -> list[Thread]:
    if ids is not None and not ids:
        return []
    query = select(Thread).options(selectinload(Thread.messages)).order_by(Thread.id)
    if ids is not None:
        query = query.where(Thread.id.in_(ids))
    return list(session.scalars(query))


def _addresses(session: Session, threads: Sequence[Thread]) -> dict[int, list[str]]:
    """Kept customer senders. Exclusions are read from the table, not a stale relationship."""
    message_ids = [message.id for thread in threads for message in thread.messages]
    excluded: set[int] = set()
    if message_ids:
        excluded = set(
            session.scalars(
                select(Exclusion.message_id).where(Exclusion.message_id.in_(message_ids))
            )
        )
    return {
        thread.id: [
            message.from_address
            for message in thread.messages
            if message.from_address
            and message.sender_kind == SenderKind.CUSTOMER
            and message.id not in excluded
        ]
        for thread in threads
    }
