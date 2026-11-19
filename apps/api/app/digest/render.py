"""Render digest content into the subject and the HTML and plain-text parts of an email.

Templates live in `templates/`, strings in `locales/`. HTML templates autoescape, so mail
subjects, names and summaries can never inject markup.
"""

from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from app.digest.content import DigestItem, ScopeRef
from app.digest.daily import DailyDigestContent
from app.digest.i18n import Translator
from app.digest.rules import Content
from app.models.enums import DigestLanguage, Priority

TEMPLATES_DIR = Path(__file__).with_name("templates")
PRIORITY_COLORS = {Priority.HIGH: "#d83931", Priority.MEDIUM: "#de7802", Priority.LOW: "#646a73"}


@dataclass(frozen=True, slots=True)
class RenderedDigest:
    subject: str
    html: str
    text: str


@cache
def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=("html.j2",), default_for_string=False),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def render_digest(
    content: Content, language: DigestLanguage, *, console_url: str
) -> RenderedDigest:
    t = Translator(language)
    tz = ZoneInfo(content.timezone)
    names = {c.category: c.name for c in content.category_counts}
    scope = scope_label(content.scope, t, names)

    if isinstance(content, DailyDigestContent):
        kind = "daily"
        first = last = content.business_date
        subject = t("digest.subject.daily", date=first.isoformat(), count=content.total)
        period = t("digest.daily.period", date=first.isoformat(), timezone=content.timezone)
        counted: list[Any] = [c for c in content.category_counts if c.count]

        def when(moment: datetime) -> str:
            return moment.astimezone(tz).strftime("%H:%M")

    else:
        kind = "weekly"
        first, last = content.week_start, content.week_end
        subject = t(
            "digest.subject.weekly",
            start=first.isoformat(),
            end=last.isoformat(),
            count=content.total,
        )
        period = t(
            "digest.weekly.period",
            start=first.isoformat(),
            end=last.isoformat(),
            timezone=content.timezone,
        )
        counted = [c for c in content.category_counts if c.count or c.previous]

        def when(moment: datetime) -> str:
            return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M")

    def when_full(moment: datetime) -> str:
        return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M")

    if content.scope != ScopeRef():
        subject = t("digest.subject.scoped", subject=subject, scope=scope)
    excluded = t(
        f"digest.{kind}.excluded",
        marketing=content.excluded.marketing,
        system=content.excluded.system_notifications,
    )

    def summary(item: DigestItem) -> str | None:
        if language == DigestLanguage.ZH_CN:
            return item.summary_zh or item.summary_en
        return item.summary_en or item.summary_zh

    def group_names(item: DigestItem) -> str:
        if not item.groups:
            return t("digest.item.unknownGroup")
        return t("digest.scope.separator").join(g.name for g in item.groups)

    context = {
        "content": content,
        "lang": language.value,
        "t": t,
        "title": t(f"digest.{kind}.title"),
        "subject": subject,
        "period": period,
        "scope": scope,
        "counted": counted,
        "excluded": excluded,
        "excluded_url": excluded_url(console_url, first, last, content.scope),
        "when": when,
        "when_full": when_full,
        "summary": summary,
        "group_names": group_names,
        "category_name": lambda code: names.get(code, code),
        "thread_url": lambda item: f"{console_url}/threads/{item.thread_id}",
        "priority_color": lambda p: PRIORITY_COLORS[Priority(p)],
        "signed": lambda n: f"+{n}" if n > 0 else str(n),
    }
    env = _environment()
    return RenderedDigest(
        subject=" ".join(subject.split()),
        html=env.get_template(f"{kind}.html.j2").render(context),
        text=env.get_template(f"{kind}.txt.j2").render(context),
    )


def scope_label(scope: ScopeRef, t: Translator, names: dict[str, str]) -> str:
    """The scope phrase. A single group or category reads the same as before."""
    parts = []
    separator = t("digest.scope.separator")
    groups = scope.groups or ((scope.group,) if scope.group is not None else ())
    if groups:
        parts.append(t("digest.scope.group", name=separator.join(group.name for group in groups)))
    categories = scope.categories or ((scope.category,) if scope.category is not None else ())
    if categories:
        parts.append(
            t(
                "digest.scope.category",
                name=separator.join(names.get(code, code) for code in categories),
            )
        )
    customer_names = [customer.name for customer in scope.customers]
    if scope.include_unassigned:
        customer_names.append(t("digest.scope.unassigned"))
    if customer_names:
        parts.append(t("digest.scope.customer", name=separator.join(customer_names)))
    return separator.join(parts) if parts else t("digest.scope.all")


def excluded_url(console_url: str, first: date, last: date, scope: ScopeRef) -> str:
    """The console's excluded mail list for the digest's local dates and group."""
    query = {"from": first.isoformat(), "to": last.isoformat()}
    groups = scope.groups or ((scope.group,) if scope.group is not None else ())
    if len(groups) == 1:
        query["group"] = groups[0].address
    return f"{console_url}/excluded?{urlencode(query)}"
