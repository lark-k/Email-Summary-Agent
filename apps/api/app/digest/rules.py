"""Recipient rules: every enabled rule gets its own digest, scoped and in its own language.

Rules are never merged, even when their recipients overlap; each delivery stays traceable
to the rule that produced it.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.digest.daily import DailyDigestContent, DigestScope, build_daily_digest
from app.models import RecipientRule
from app.models.enums import DigestLanguage, DigestPeriod


@dataclass(frozen=True, slots=True)
class RuleDigest:
    rule_id: int
    language: DigestLanguage
    recipients: tuple[str, ...]
    # The rule as it was when the content was built; kept with the digest.
    snapshot: dict[str, Any]
    content: DailyDigestContent
    # False when the rule skips empty digests and no thread is in scope.
    send: bool


def rule_scope(rule: RecipientRule) -> DigestScope:
    return DigestScope(mail_group_id=rule.mail_group_id, category_id=rule.category_id)


def rule_recipients(rule: RecipientRule) -> tuple[str, ...]:
    return tuple(dict.fromkeys(r.strip().lower() for r in rule.recipients if r.strip()))


def rule_snapshot(rule: RecipientRule) -> dict[str, Any]:
    group = rule.mail_group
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


def daily_rule_digests(session: Session, day: date, *, tz: ZoneInfo) -> list[RuleDigest]:
    """The daily digest of `day` for every enabled daily rule, in rule order."""
    rules = session.scalars(
        select(RecipientRule)
        .where(RecipientRule.enabled, RecipientRule.period == DigestPeriod.DAILY)
        .options(selectinload(RecipientRule.mail_group), selectinload(RecipientRule.category))
        .order_by(RecipientRule.id)
    ).all()
    digests = []
    for rule in rules:
        content = build_daily_digest(session, day, tz=tz, scope=rule_scope(rule))
        digests.append(
            RuleDigest(
                rule_id=rule.id,
                language=rule.language,
                recipients=rule_recipients(rule),
                snapshot=rule_snapshot(rule),
                content=content,
                send=content.total > 0 or not rule.skip_if_empty,
            )
        )
    return digests
