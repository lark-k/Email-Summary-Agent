"""Recipient rules: every enabled rule gets its own digest, scoped and in its own language.

Rules are never merged, even when their recipients overlap; each delivery stays traceable
to the rule that produced it. Late additions depend on the rule's earlier digests.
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
    return DigestScope(mail_group_id=rule.mail_group_id, category_id=rule.category_id)


def rule_recipients(rule: RecipientRule) -> tuple[str, ...]:
    return tuple(dict.fromkeys(r.strip().lower() for r in rule.recipients if r.strip()))


def rule_snapshot(rule: RecipientRule) -> dict[str, Any]:
    group = rule.mail_group
    if group is not None:
        from sqlalchemy.orm import object_session

        from app.learning.configs import active_config

        session = object_session(rule)
        current = active_config(session) if session is not None else None
        if current is not None:
            group = next(
                (MailGroup(**g) for g in current.snapshot["groups"] if g["id"] == group.id), group
            )
    return {
        "id": rule.id,
        "name": rule.name,
        "period": rule.period.value,
        "mail_group": (
            {"id": group.id, "address": group.address, "name": group.name} if group else None
        ),
        "category": rule.category.code if rule.category else None,
        "recipients": list(rule_recipients(rule)),
        "language": rule.language.value,
        "skip_if_empty": rule.skip_if_empty,
    }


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
        .options(selectinload(RecipientRule.mail_group), selectinload(RecipientRule.category))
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
