"""Rule filters: mark system notifications and ads so they never reach classification.

System notifications are checked first and apply to everyone. The allow lists come
next and keep a sender out of every ad rule. Excluded mail is only marked with an
`exclusion` row, never deleted, and every row records the rule that matched and what
it matched on. Rules run on stored messages after threading; the threads of excluded
mail are refreshed so an auto-reply or ad does not count as customer activity.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.delivery.bounces import link_bounce
from app.learning.isolation import invalidate_confirmations, lock_confirmation_changes
from app.models import Exclusion, FilterEntry, Message, Thread
from app.models.enums import ExclusionKind, FilterAction, FilterTarget
from app.pipeline.cleaning import CleaningRules, clean_messages
from app.pipeline.threads import domain_of, refresh_threads


class FilterRule(StrEnum):
    """Reason codes stored in `exclusion.rule`; the console translates them."""

    BOUNCE = "bounce"
    AUTO_SUBMITTED = "auto_submitted"
    OUT_OF_OFFICE = "out_of_office"
    BLOCKED_SENDER = "blocked_sender"
    BLOCKED_DOMAIN = "blocked_domain"
    BLOCKED_KEYWORD = "blocked_keyword"
    GMAIL_SPAM = "gmail_spam"
    GMAIL_PROMOTIONS = "gmail_promotions"
    LIST_UNSUBSCRIBE_BULK = "list_unsubscribe_bulk"
    # Allow-list matches keep mail; they are counted, not stored.
    ALLOWED_SENDER = "allowed_sender"
    ALLOWED_DOMAIN = "allowed_domain"


@dataclass(frozen=True, slots=True)
class FilterRules:
    """Allow and block lists, normalized: lowercase domains and senders."""

    allowed_domains: frozenset[str] = frozenset()
    allowed_senders: frozenset[str] = frozenset()
    blocked_domains: frozenset[str] = frozenset()
    blocked_senders: frozenset[str] = frozenset()
    blocked_keywords: tuple[str, ...] = ()

    @classmethod
    def from_settings(cls, settings: Settings) -> "FilterRules":
        return cls(
            allowed_domains=frozenset(settings.allowed_domains),
            allowed_senders=frozenset(settings.allowed_senders),
            blocked_domains=frozenset(settings.blocked_domains),
            blocked_senders=frozenset(settings.blocked_senders),
            blocked_keywords=tuple(settings.blocked_keywords),
        )

    def with_entries(self, entries: Iterable[FilterEntry]) -> "FilterRules":
        """These lists plus the stored entries."""
        lists: dict[tuple[FilterAction, FilterTarget], list[str]] = {}
        for entry in entries:
            lists.setdefault((entry.action, entry.target), []).append(entry.value)

        def more(action: FilterAction, target: FilterTarget) -> list[str]:
            return lists.get((action, target), [])

        allow, block = FilterAction.ALLOW, FilterAction.BLOCK
        sender, domain = FilterTarget.SENDER, FilterTarget.DOMAIN
        keywords = dict.fromkeys([*self.blocked_keywords, *more(block, FilterTarget.KEYWORD)])
        return FilterRules(
            allowed_domains=self.allowed_domains | set(more(allow, domain)),
            allowed_senders=self.allowed_senders | set(more(allow, sender)),
            blocked_domains=self.blocked_domains | set(more(block, domain)),
            blocked_senders=self.blocked_senders | set(more(block, sender)),
            blocked_keywords=tuple(keywords),
        )


def load_filter_rules(session: Session, base: FilterRules) -> FilterRules:
    """`base`, from the environment, plus the entries stored now; read for every run."""
    from app.learning.configs import active_config, filter_rules

    current = active_config(session)
    if current is not None:
        return filter_rules(current.snapshot)
    return base.with_entries(session.scalars(select(FilterEntry).order_by(FilterEntry.id)))


@dataclass(frozen=True, slots=True)
class RuleHit:
    kind: ExclusionKind
    rule: FilterRule
    # What matched, e.g. `auto-submitted: auto-replied`.
    detail: str


# Subject prefixes of out-of-office replies that carry no auto-reply header.
OUT_OF_OFFICE_SUBJECT = re.compile(
    r"^\s*(?:"
    r"out of (?:the )?office|automatic reply|auto[- ]?reply|autoreply|auto[- ]?response"
    r"|自动回复|自动答复|自動回覆|自動回復"
    r"|(?:外出|休假|不在办公室)\s*[:：]"
    r")",
    re.IGNORECASE,
)
BOUNCE_SENDERS = ("mailer-daemon",)
# RFC 3834; `auto-generated` is left out because ticket portals send real requests with it.
AUTO_REPLIED = "auto-replied"
AUTO_REPLY_HEADERS = ("x-autoreply", "x-autorespond")


def _header(message: Message, name: str) -> str | None:
    values = message.headers.get(name) or []
    return values[0] if values else None


def system_notification(message: Message) -> RuleHit | None:
    """Bounces first, then auto-reply headers, then out-of-office subjects."""
    kind = ExclusionKind.SYSTEM_NOTIFICATION
    sender = message.from_address or ""
    if sender.partition("@")[0] in BOUNCE_SENDERS:
        return RuleHit(kind, FilterRule.BOUNCE, f"from: {sender}")
    content_type = (_header(message, "content-type") or "").strip().lower()
    if content_type.startswith("multipart/report"):
        return RuleHit(kind, FilterRule.BOUNCE, "content-type: multipart/report")
    if _header(message, "x-failed-recipients") is not None:
        return RuleHit(kind, FilterRule.BOUNCE, "x-failed-recipients")

    auto_submitted = (_header(message, "auto-submitted") or "").strip().lower()
    if auto_submitted.startswith(AUTO_REPLIED):
        return RuleHit(kind, FilterRule.AUTO_SUBMITTED, f"auto-submitted: {AUTO_REPLIED}")
    for name in AUTO_REPLY_HEADERS:
        value = _header(message, name)
        if value is not None and value.strip().lower() not in ("no", "false", "0"):
            return RuleHit(kind, FilterRule.AUTO_SUBMITTED, name)
    if (_header(message, "precedence") or "").strip().lower() == "auto_reply":
        return RuleHit(kind, FilterRule.AUTO_SUBMITTED, "precedence: auto_reply")

    match = OUT_OF_OFFICE_SUBJECT.match(message.subject or "")
    if match:
        return RuleHit(kind, FilterRule.OUT_OF_OFFICE, f"subject: {match.group(0).strip()}")
    return None


SPAM_LABEL = "SPAM"
PROMOTIONS_LABEL = "CATEGORY_PROMOTIONS"


def matching_domain(domain: str | None, domains: Collection[str]) -> str | None:
    """The listed domain that `domain` equals or is a subdomain of."""
    if not domain:
        return None
    for listed in domains:
        if domain == listed or domain.endswith("." + listed):
            return listed
    return None


def allow_rule(message: Message, rules: FilterRules) -> FilterRule | None:
    sender = message.from_address
    if sender and sender in rules.allowed_senders:
        return FilterRule.ALLOWED_SENDER
    if matching_domain(domain_of(sender), rules.allowed_domains):
        return FilterRule.ALLOWED_DOMAIN
    return None


def marketing(message: Message, rules: FilterRules) -> RuleHit | None:
    """Admin block lists first, then Gmail labels, then bulk-mail headers."""
    kind = ExclusionKind.MARKETING
    sender = message.from_address
    if sender and sender in rules.blocked_senders:
        return RuleHit(kind, FilterRule.BLOCKED_SENDER, f"sender: {sender}")
    domain = matching_domain(domain_of(sender), rules.blocked_domains)
    if domain:
        return RuleHit(kind, FilterRule.BLOCKED_DOMAIN, f"domain: {domain}")
    subject = (message.subject or "").casefold()
    for keyword in rules.blocked_keywords:
        if keyword.casefold() in subject:
            return RuleHit(kind, FilterRule.BLOCKED_KEYWORD, f"keyword: {keyword}")

    labels = message.gmail_label_ids
    if SPAM_LABEL in labels:
        return RuleHit(kind, FilterRule.GMAIL_SPAM, f"label: {SPAM_LABEL}")
    if PROMOTIONS_LABEL in labels:
        return RuleHit(kind, FilterRule.GMAIL_PROMOTIONS, f"label: {PROMOTIONS_LABEL}")

    # Group mail carries `List-Unsubscribe` with `Precedence: list`; only bulk counts.
    precedence = {v.strip().lower() for v in message.headers.get("precedence") or []}
    if message.headers.get("list-unsubscribe") and "bulk" in precedence:
        return RuleHit(
            kind, FilterRule.LIST_UNSUBSCRIBE_BULK, "list-unsubscribe + precedence: bulk"
        )
    return None


def evaluate(message: Message, rules: FilterRules) -> RuleHit | None:
    """The first rule that excludes the message, or None to keep it."""
    hit = system_notification(message)
    if hit is not None:
        return hit
    if allow_rule(message, rules) is not None:
        return None
    return marketing(message, rules)


@dataclass(slots=True)
class FilterReport:
    checked: int = 0
    marketing: int = 0
    system_notifications: int = 0
    by_rule: Counter[str] = field(default_factory=Counter)
    # Messages an ad rule matched but an allow list kept, by allow rule.
    allowed: Counter[str] = field(default_factory=Counter)
    # Threads whose mail was excluded in this run; already refreshed.
    thread_ids: list[int] = field(default_factory=list)


def apply_filters(
    session: Session,
    message_ids: Iterable[int],
    *,
    rules: FilterRules,
    company_domains: Collection[str],
) -> FilterReport:
    """Mark the given messages that match a rule. The caller owns the transaction.

    Messages that already carry an exclusion, including a manual one, are left alone.
    """
    report = FilterReport()
    ids = list(dict.fromkeys(message_ids))
    if not ids:
        return report
    lock_confirmation_changes(session)
    messages = session.scalars(
        select(Message)
        .where(Message.id.in_(ids), ~Message.exclusion.has())
        .order_by(Message.internal_date, Message.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()

    touched: dict[int, None] = {}
    for message in messages:
        if "exclusion" in message.locked_fields:
            continue
        report.checked += 1
        hit = evaluate(message, rules)
        if hit is None:
            allowed = allow_rule(message, rules)
            if allowed is not None and marketing(message, rules) is not None:
                report.allowed[allowed] += 1
            continue
        created = session.scalar(
            insert(Exclusion)
            .values(message_id=message.id, kind=hit.kind, rule=hit.rule, detail=hit.detail)
            .on_conflict_do_nothing(index_elements=[Exclusion.message_id])
            .returning(Exclusion.id)
        )
        if created is None:
            continue
        if hit.kind == ExclusionKind.MARKETING:
            report.marketing += 1
        else:
            report.system_notifications += 1
            if hit.rule == FilterRule.BOUNCE:
                link_bounce(session, message)
        report.by_rule[hit.rule] += 1
        if message.thread_id is not None:
            touched[message.thread_id] = None

    report.thread_ids = list(touched)
    invalidate_confirmations(session, report.thread_ids, reason="input_changed")
    refresh_threads(session, report.thread_ids, company_domains=company_domains)
    return report


def restore_messages(
    session: Session,
    exclusions: Collection[Exclusion],
    *,
    company_domains: Collection[str],
    cleaning: CleaningRules,
) -> list[int]:
    """Keep excluded mail after all; returns the restored message ids.

    The exclusions are deleted and the mail is cleaned, so its threads count it as customer
    activity and the next classification run picks them up. The filters only check new
    mail, so restored mail is not excluded again.
    """
    if not exclusions:
        return []
    lock_confirmation_changes(session)
    # A manual correction must be withdrawn through its audit record.
    if any("exclusion" in e.message.locked_fields for e in exclusions):
        raise AppError(ErrorCode.CONFLICT, 409, [{"code": "annotation_locked"}])
    message_ids = [e.message_id for e in exclusions]
    thread_ids = {e.message.thread_id for e in exclusions if e.message.thread_id is not None}
    list(
        session.scalars(
            select(Thread).where(Thread.id.in_(thread_ids)).order_by(Thread.id).with_for_update()
        )
    )
    invalidate_confirmations(session, thread_ids, reason="input_changed")
    for exclusion in exclusions:
        session.delete(exclusion)
    session.flush()
    clean_messages(session, message_ids, rules=cleaning)
    refresh_threads(session, thread_ids, company_domains=company_domains)
    return message_ids
