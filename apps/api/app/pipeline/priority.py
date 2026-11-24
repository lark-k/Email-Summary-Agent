"""Priority: a manual override, else the category default, optionally raised by boost rules.

The model never sets priority. A manual override is an annotation that sets
`classification.priority` and locks the `priority` field; it wins until the lock is
removed. Boost rules (customer domains, signals) raise the default one level, at most to
high, and stay off until they are validated on real samples.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.models import Classification, EffectiveConfig, Message, PriorityRule, Thread
from app.models.enums import Priority, Signal
from app.pipeline.classify import customer_messages
from app.pipeline.filters import matching_domain
from app.pipeline.threads import domain_of

LEVELS = (Priority.LOW, Priority.MEDIUM, Priority.HIGH)
DEFAULT_PRIORITY = Priority.MEDIUM
OVERRIDE_FIELD = "priority"


@dataclass(frozen=True, slots=True)
class BoostRules:
    enabled: bool = False
    domains: frozenset[str] = frozenset()
    signals: frozenset[Signal] = frozenset()

    @classmethod
    def from_settings(cls, settings: Settings) -> "BoostRules":
        return cls(
            enabled=settings.priority_boost_enabled,
            domains=frozenset(settings.priority_boost_domains),
            signals=frozenset(settings.priority_boost_signals),
        )


def raise_one(priority: Priority) -> Priority:
    return LEVELS[min(LEVELS.index(priority) + 1, len(LEVELS) - 1)]


def is_boosted(
    rules: BoostRules, *, signals: Collection[str], sender_domains: Iterable[str | None]
) -> bool:
    if not rules.enabled:
        return False
    if any(matching_domain(domain, rules.domains) for domain in sender_domains):
        return True
    return any(s.value in signals for s in rules.signals)


def effective_priority(
    default: Priority | None,
    *,
    rules: BoostRules,
    signals: Collection[str] = (),
    sender_domains: Iterable[str | None] = (),
) -> Priority:
    """The category default, raised one level when a boost rule matches."""
    priority = default or DEFAULT_PRIORITY
    if is_boosted(rules, signals=signals, sender_domains=sender_domains):
        return raise_one(priority)
    return priority


@dataclass(slots=True)
class PriorityReport:
    checked: int = 0
    # Threads whose stored priority changed in this run.
    changed: int = 0
    # Threads kept at their manual override.
    overridden: int = 0
    boosted: int = 0
    by_priority: dict[str, int] = field(default_factory=dict)


def prioritize_threads(
    session: Session,
    thread_ids: Iterable[int],
    *,
    rules: BoostRules,
    effective: EffectiveConfig | None = None,
) -> PriorityReport:
    """Set the priority of the given classified threads. The caller owns the transaction.

    Run it after classification and again after category defaults or boost rules change.
    """
    report = PriorityReport()
    ids = list(dict.fromkeys(thread_ids))
    if not ids:
        return report
    from app.learning.configs import active_config

    current = effective or active_config(session)
    defaults: Mapping[int, Priority]
    if current is None:
        defaults = {
            rule.category_id: rule.priority for rule in session.scalars(select(PriorityRule))
        }
    else:
        defaults = {
            int(k): Priority(v) for k, v in current.snapshot["priority"]["defaults"].items()
        }
        boost = current.snapshot["priority"]["boost"]
        rules = BoostRules(
            enabled=boost["enabled"],
            domains=frozenset(boost["domains"]),
            signals=frozenset(Signal(v) for v in boost["signals"]),
        )
    rows = session.scalars(
        select(Classification)
        .where(Classification.thread_id.in_(ids))
        .options(
            selectinload(Classification.thread)
            .selectinload(Thread.messages)
            .selectinload(Message.exclusion)
        )
        .order_by(Classification.thread_id)
        .with_for_update(of=Classification)
        .execution_options(populate_existing=True)
    )
    for row in rows:
        report.checked += 1
        if OVERRIDE_FIELD in (row.locked_fields or ()):
            report.overridden += 1
        else:
            default = defaults.get(row.category_id) if row.category_id is not None else None
            domains = [domain_of(m.from_address) for m in customer_messages(row.thread.messages)]
            priority = effective_priority(
                default, rules=rules, signals=row.signals, sender_domains=domains
            )
            if priority != (default or DEFAULT_PRIORITY):
                report.boosted += 1
            if row.priority != priority:
                row.priority = priority
                report.changed += 1
        if row.priority is not None:
            key = row.priority.value
            report.by_priority[key] = report.by_priority.get(key, 0) + 1
    session.flush()
    return report
