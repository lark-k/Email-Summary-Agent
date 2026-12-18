"""Bring the editable working copy back to a stored snapshot.

Discarding a candidate or rolling back only moves pointers; without this the console
tables would keep their edits and the next change would build them into a candidate
again. Values from the environment or rule files cannot be written back, and a group that
mail or recipient rules already use is disabled rather than deleted, so those differences
are returned for the console to show.
"""

from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.configs import json_value, working_snapshot
from app.learning.diff import Change, set_members, snapshot_changes
from app.learning.examples import eligible_query, working_example_set
from app.learning.suggestion_rules import apply_rule, rule_in_snapshot
from app.llm.embedding import embedding_settings
from app.models import (
    AppSetting,
    Category,
    EffectiveConfig,
    Example,
    FilterEntry,
    MailGroup,
    MessageGroup,
    PriorityRule,
    Suggestion,
)
from app.models.app_setting import SETTINGS_ROW_ID
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import FilterAction, FilterTarget, Priority
from app.models.recipient_rule import recipient_rule_group
from app.pipeline.filters import FilterRules

logger = structlog.get_logger(__name__)

FILTER_LISTS = {
    "allowed_domains": (FilterAction.ALLOW, FilterTarget.DOMAIN),
    "allowed_senders": (FilterAction.ALLOW, FilterTarget.SENDER),
    "blocked_domains": (FilterAction.BLOCK, FilterTarget.DOMAIN),
    "blocked_senders": (FilterAction.BLOCK, FilterTarget.SENDER),
    "blocked_keywords": (FilterAction.BLOCK, FilterTarget.KEYWORD),
}
GROUP_FIELDS = ("address", "list_id", "name", "enabled")


def restore_working_copy(
    session: Session, settings: Settings, target: EffectiveConfig, *, user_id: int
) -> list[Change]:
    """Call under `lock_confirmation_changes`. Returns what still differs from `target`."""
    snapshot = target.snapshot
    now = datetime.now(UTC)
    _company_domains(session, settings, snapshot["company_domains"])
    row = session.get(AppSetting, SETTINGS_ROW_ID)
    if row is None and ("workflows" in snapshot or settings.classification_url):
        row = AppSetting(id=SETTINGS_ROW_ID)
        session.add(row)
    if row is not None:
        row.workflows = snapshot.get("workflows", {})
    _categories(session, snapshot["pipeline"]["categories"], now)
    _groups(session, snapshot["groups"])
    _filters(session, settings, snapshot["filters"])
    _priorities(session, snapshot["priority"]["defaults"])
    _suggestions(session, settings, snapshot, user_id=user_id, now=now)
    _examples(session, target.example_set_version_id, user_id=user_id, now=now)
    session.flush()

    working = working_snapshot(session, settings)
    version = working_example_set(
        session, user_id=user_id, keep_empty=target.example_set_version_id is not None
    )
    working["example_set_version_id"] = version.id if version is not None else None
    if embedding_settings(settings) is None:
        working["embedding"] = snapshot.get("embedding")
    unresolved = snapshot_changes(snapshot, working)
    logger.info(
        "working_copy_restored",
        user_id=user_id,
        effective_config_id=target.id,
        unresolved=[".".join(c.path) for c in unresolved],
    )
    return unresolved


def _company_domains(session: Session, settings: Settings, domains: list[str]) -> None:
    row = session.get(AppSetting, SETTINGS_ROW_ID)
    stored = row.company_domains if row is not None else None
    if sorted(set(stored if stored is not None else settings.company_domains)) == domains:
        return
    if row is None:
        row = AppSetting(id=SETTINGS_ROW_ID)
        session.add(row)
    # Back to the environment value when that is what the snapshot recorded.
    row.company_domains = None if sorted(set(settings.company_domains)) == domains else domains


def _categories(session: Session, items: list[dict[str, Any]], now: datetime) -> None:
    """Archive categories the snapshot no longer offers, and restore the ones it does.

    Rows are never deleted: historical classifications keep their category id.
    """
    rows = {row.id: row for row in session.scalars(select(Category))}
    present = {int(item["id"]) for item in items}
    for row in rows.values():
        if row.code == UNCLASSIFIED_CODE:
            row.archived_at = None
        elif row.id not in present and row.archived_at is None:
            row.archived_at = now
    for item in items:
        row = rows.get(int(item["id"]))
        if row is None or row.code != item["code"]:
            continue
        row.name = item["name"]
        if "name_zh" in item:
            row.name_zh = item["name_zh"]
        if "description" in item:
            row.description_en = item["description"]
        if "description_zh" in item:
            row.description_zh = item["description_zh"]
        if "sort_order" in item:
            row.sort_order = int(item["sort_order"])
        row.archived_at = None
    session.flush()


def _groups(session: Session, groups: list[dict[str, Any]]) -> None:
    wanted = {g["id"]: g for g in groups}
    rows = list(session.scalars(select(MailGroup).order_by(MailGroup.id)))
    kept: list[MailGroup] = []
    for group in rows:
        if group.id in wanted:
            kept.append(group)
        elif _group_used(session, group.id):
            group.enabled = False
            kept.append(group)
        else:
            session.delete(group)
    session.flush()
    for group in kept:
        values = wanted.get(group.id)
        if values is None:
            continue
        others = [g for g in kept if g.id != group.id]
        # A disabled group still holding the address would break uniqueness; it stays reported.
        if any(
            values[name] is not None and getattr(g, name) == values[name]
            for g in others
            for name in ("address", "list_id")
        ):
            continue
        for name in GROUP_FIELDS:
            setattr(group, name, values[name])
        session.flush()


def _group_used(session: Session, group_id: int) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(MessageGroup.mail_group_id == group_id)
                | exists().where(recipient_rule_group.c.mail_group_id == group_id)
            )
        )
    )


def _filters(session: Session, settings: Settings, filters: dict[str, list[str]]) -> None:
    environment = json_value(FilterRules.from_settings(settings))
    entries = list(session.scalars(select(FilterEntry).order_by(FilterEntry.id)))
    for name, (action, target) in FILTER_LISTS.items():
        rows = [e for e in entries if (e.action, e.target) == (action, target)]
        wanted = [v for v in filters[name] if v not in environment[name]]
        if name == "blocked_keywords":
            # Keywords keep their order, so a differing sequence is written again.
            if [r.value for r in rows] == wanted:
                continue
            stale, present = rows, set()
        else:
            stale = [r for r in rows if r.value not in wanted]
            present = {r.value for r in rows}
        for row in stale:
            session.delete(row)
        session.flush()
        session.add_all(
            FilterEntry(action=action, target=target, value=value)
            for value in wanted
            if value not in present
        )
    session.flush()


def _priorities(session: Session, defaults: dict[str, str]) -> None:
    rows = {r.category_id: r for r in session.scalars(select(PriorityRule))}
    for category_id, rule in rows.items():
        value = defaults.get(str(category_id))
        if value is None:
            session.delete(rule)
        else:
            rule.priority = Priority(value)
    for key, value in defaults.items():
        if int(key) not in rows and session.get(Category, int(key)) is not None:
            session.add(PriorityRule(category_id=int(key), priority=Priority(value)))


def _suggestions(
    session: Session,
    settings: Settings,
    snapshot: dict[str, Any],
    *,
    user_id: int,
    now: datetime,
) -> None:
    """Revoke rules the snapshot lacks; accept again revoked ones it still has."""
    session.flush()
    rows = list(
        session.scalars(
            select(Suggestion)
            .where(Suggestion.status.in_(("accepted", "revoked")))
            .order_by(Suggestion.decided_at, Suggestion.id)
            .execution_options(populate_existing=True)
        )
    )
    for row in rows:
        if row.status == "accepted" and not rule_in_snapshot(
            snapshot, row.kind, row.accepted_payload or {}
        ):
            row.status = "revoked"
            row.revoked_by_id = user_id
            row.revoked_at = now
            row.filter_entry_id = None
    session.flush()
    # A revoked rule the snapshot still has comes back once, unless something else carries it.
    working = working_snapshot(session, settings)
    for row in rows:
        payload = row.accepted_payload or {}
        if row.status != "revoked" or not rule_in_snapshot(snapshot, row.kind, payload):
            continue
        if row.kind == "domain_filter":
            # The list entry itself was restored above; this only relinks the decision.
            if any(o.status == "accepted" and o.accepted_payload == payload for o in rows):
                continue
            row.filter_entry_id = session.scalar(
                select(FilterEntry.id).where(
                    FilterEntry.action == FilterAction(payload["action"]),
                    FilterEntry.target == FilterTarget.DOMAIN,
                    FilterEntry.value == payload["value"],
                )
            )
        elif rule_in_snapshot(working, row.kind, payload):
            continue
        else:
            apply_rule(working, row.kind, payload)
        row.status = "accepted"
        row.revoked_by_id = None
        row.revoked_at = None
        row.revocation_note = None


def _examples(session: Session, version_id: int | None, *, user_id: int, now: datetime) -> None:
    """Enable the set's members and disable newer revisions that would replace them."""
    members = set(set_members(session, version_id))
    by_thread: dict[int, list[Example]] = {}
    for example in session.scalars(
        eligible_query()
        .order_by(Example.id)
        .with_for_update(of=Example)
        .execution_options(populate_existing=True)
    ):
        by_thread.setdefault(example.thread_id, []).append(example)
    for examples in by_thread.values():
        member = next((e for e in reversed(examples) if e.id in members), None)
        for example in examples:
            if example is member:
                example.disabled_at = None
                example.disabled_by_id = None
            elif example.disabled_at is None and (member is None or example.id > member.id):
                example.disabled_at = now
                example.disabled_by_id = user_id
