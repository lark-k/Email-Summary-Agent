"""Recipient rules: every enabled rule gets its own digest, scoped and in its own language.

Rules are never merged, even when their recipients overlap; each delivery stays traceable
to the rule that produced it. A rule is not a department scope: it selects mail on its
own, including for an address that never signs in. Late additions depend on the rule's
earlier digests.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.digest.content import DigestQuery, DigestScope
from app.digest.daily import DailyDigestContent, build_daily_digest
from app.digest.late import late_items
from app.digest.weekly import WeeklyDigestContent, build_weekly_digest
from app.models import MailGroup, RecipientRule
from app.models.enums import DigestLanguage, DigestPeriod

Content = DailyDigestContent | WeeklyDigestContent


@dataclass(frozen=True, slots=True)
class RuleDigest:
    rule_id: int
    language: DigestLanguage
    recipients: tuple[str, ...]
    # The rule as it was when the content was built; kept with the digest.
    snapshot: dict[str, Any]
    content: Content
    # False when the rule skips empty digests and the digest has nothing to report.
    send: bool


def rule_scope(rule: RecipientRule) -> DigestScope:
    return DigestScope(
        mail_group_ids=frozenset(group.id for group in rule.groups),
        category_ids=frozenset(category.id for category in rule.categories),
        customer_ids=frozenset(customer.id for customer in rule.customers),
        include_unassigned=rule.include_unassigned,
    )


def rule_recipients(rule: RecipientRule) -> tuple[str, ...]:
    return tuple(dict.fromkeys(r.strip().lower() for r in rule.recipients if r.strip()))


def rule_snapshot(rule: RecipientRule) -> dict[str, Any]:
    groups = _snapshot_groups(rule)
    categories = sorted(rule.categories, key=lambda category: (category.sort_order, category.id))
    customers = sorted(rule.customers, key=lambda customer: (customer.name_key, customer.id))
    return {
        "id": rule.id,
        "name": rule.name,
        "period": rule.period.value,
        "mail_group": _group_dict(groups[0]) if len(groups) == 1 else None,
        "mail_groups": [_group_dict(group) for group in groups],
        "category": categories[0].code if len(categories) == 1 else None,
        "categories": [category.code for category in categories],
        "customers": [{"id": customer.id, "name": customer.name} for customer in customers],
        "include_unassigned": rule.include_unassigned,
        "recipients": list(rule_recipients(rule)),
        "language": rule.language.value,
        "skip_if_empty": rule.skip_if_empty,
    }


def _group_dict(group: MailGroup) -> dict[str, Any]:
    return {"id": group.id, "address": group.address, "name": group.name}


def _snapshot_groups(rule: RecipientRule) -> list[MailGroup]:
    """Groups as stored, with names from the active configuration when it has them."""
    from sqlalchemy.orm import object_session

    from app.learning.configs import active_config

    groups = list(rule.groups)
    session = object_session(rule)
    current = active_config(session) if session is not None else None
    if current is not None:
        by_id = {group["id"]: group for group in current.snapshot["groups"]}
        groups = [MailGroup(**by_id[group.id]) if group.id in by_id else group for group in groups]
    return sorted(groups, key=lambda group: group.address)


def daily_rule_digests(
    session: Session, day: date, *, tz: ZoneInfo, rule_ids: Collection[int] | None = None
) -> list[RuleDigest]:
    """The daily digest of `day` for every enabled daily rule, in rule order."""
    return _rule_digests(
        session,
        DigestPeriod.DAILY,
        lambda scope: build_daily_digest(session, day, tz=tz, scope=scope),
        rule_ids,
    )


def weekly_rule_digests(
    session: Session, week_start: date, *, tz: ZoneInfo, rule_ids: Collection[int] | None = None
) -> list[RuleDigest]:
    """The weekly digest of the week from Monday `week_start` for every enabled weekly rule."""
    return _rule_digests(
        session,
        DigestPeriod.WEEKLY,
        lambda scope: build_weekly_digest(session, week_start, tz=tz, scope=scope),
        rule_ids,
    )


def _rule_digests(
    session: Session,
    period: DigestPeriod,
    build: Callable[[DigestScope], Content],
    rule_ids: Collection[int] | None,
) -> list[RuleDigest]:
    query = (
        select(RecipientRule)
        .where(RecipientRule.enabled, RecipientRule.period == period)
        .options(
            selectinload(RecipientRule.groups),
            selectinload(RecipientRule.categories),
            selectinload(RecipientRule.customers),
        )
        .order_by(RecipientRule.id)
    )
    if rule_ids is not None:
        query = query.where(RecipientRule.id.in_(rule_ids))
    rules = session.scalars(query).all()
    digests = []
    for rule in rules:
        scope = rule_scope(rule)
        content = build(scope)
        late = late_items(DigestQuery(session, scope), rule.id, period, content.period_start)
        content = content.model_copy(update={"late": late})
        digests.append(
            RuleDigest(
                rule_id=rule.id,
                language=rule.language,
                recipients=rule_recipients(rule),
                snapshot=rule_snapshot(rule),
                content=content,
                send=not (content.is_empty and rule.skip_if_empty),
            )
        )
    return digests
