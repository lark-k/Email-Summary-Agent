"""Deterministic mining from confirmed example-purpose corrections, never held-out labels."""

import copy
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.learning.configs import config_hash, ensure_active, save_snapshot, working_snapshot
from app.learning.examples import eligible_query
from app.learning.isolation import lock_confirmation_changes
from app.learning.redaction import RedactionPolicy, readable
from app.learning.suggestion_rules import apply_rule
from app.models import (
    Annotation,
    AnnotationConfirmation,
    Category,
    ConfigState,
    EffectiveConfig,
    FilterEntry,
    Message,
    Suggestion,
)
from app.models.enums import FilterAction, FilterTarget, SenderKind

logger = structlog.get_logger(__name__)
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")
FIELDS = ("category", "cleaned_body", "is_marketing", "exclusion")


@dataclass
class Proposal:
    kind: str
    payload: dict[str, Any]
    evidence: list[dict[str, Any]]

    @property
    def key(self) -> str:
        return config_hash({"kind": self.kind, "payload": self.payload})


def _tail(old: Any, new: Any, policy: RedactionPolicy) -> str | None:
    """Only repeated removed tail paragraphs can propose a literal disclaimer rule."""
    if not isinstance(old, str) or not isinstance(new, str) or not new.strip():
        return None
    old, new = old.strip(), new.strip()
    if not old.startswith(new) or not old[len(new) :].startswith("\n"):
        return None
    tail = old[len(new) :].strip()
    if not tail:
        return None
    literal = tail.splitlines()[0].strip()
    if not 12 <= len(literal) <= 200 or literal != readable(literal):
        return None
    # Rules must match the literal source. Do not retain identifiers as rule text,
    # even when masking was disabled for example generation.
    if policy.redact(literal) != literal:
        return None
    return literal


def collect_proposals(session: Session, settings: Settings, now: datetime) -> list[Proposal]:
    start = now - timedelta(days=settings.suggestion_lookback_days)
    sources = session.execute(
        select(Annotation, AnnotationConfirmation)
        .join(AnnotationConfirmation, AnnotationConfirmation.annotation_id == Annotation.id)
        .where(
            Annotation.status == "active",
            Annotation.confirmation_status == "confirmed",
            Annotation.purpose == "example",
            AnnotationConfirmation.active,
            AnnotationConfirmation.purpose == "example",
            Annotation.field.in_(FIELDS),
            Annotation.created_at >= start,
            Annotation.created_at <= now,
        )
        .order_by(Annotation.id)
    ).all()
    thread_ids = {a.thread_id for a, _ in sources}
    messages = (
        list(
            session.scalars(
                select(Message)
                .where(
                    Message.thread_id.in_(thread_ids), Message.sender_kind == SenderKind.CUSTOMER
                )
                .order_by(Message.internal_date, Message.dedup_key)
            )
        )
        if thread_ids
        else []
    )
    by_id = {m.id: m for m in messages}
    latest = {m.thread_id: m for m in messages}
    examples: dict[int, int] = {}
    for row in session.scalars(eligible_query().order_by("id")):
        examples[row.confirmation_id] = row.id
    categories = {c.code: c.description_en for c in session.scalars(select(Category))}
    # A thread contributes one vote to a grouping, regardless of repeated annotations.
    votes: dict[tuple, dict[int, tuple[Any, dict]]] = defaultdict(dict)
    tails: dict[str, dict[int, dict]] = defaultdict(dict)
    pairs: dict[tuple[str, str], dict[int, dict]] = defaultdict(dict)
    for annotation, confirmation in sources:
        if annotation.old_value == annotation.new_value:
            continue
        message = (
            by_id.get(annotation.message_id)
            if annotation.message_id
            else latest.get(annotation.thread_id)
        )
        if message is None:
            continue
        sender = message.from_address.strip().lower()
        domain = sender.rpartition("@")[2]
        if not DOMAIN.fullmatch(domain):
            continue
        evidence = {
            "annotation_id": annotation.id,
            "confirmation_id": confirmation.id,
            "thread_id": annotation.thread_id,
            "example_id": examples.get(confirmation.id),
        }
        if annotation.field in {"is_marketing", "exclusion"}:
            label = None
            if annotation.field == "is_marketing" and isinstance(annotation.new_value, bool):
                label = "block" if annotation.new_value else "allow"
            elif annotation.new_value == "marketing":
                label = "block"
            elif annotation.old_value == "marketing" and annotation.new_value is None:
                label = "allow"
            if label:
                votes[("domain_filter", "domain", domain)][annotation.thread_id] = (label, evidence)
        elif annotation.field == "category" and annotation.new_value in categories:
            if annotation.new_value == "unclassified":
                continue
            for target, value in (("sender", sender), ("domain", domain)):
                votes[("category_hint", target, value)][annotation.thread_id] = (
                    annotation.new_value,
                    evidence,
                )
            old = annotation.old_value
            if old in categories and old not in {"unclassified", annotation.new_value}:
                pair = tuple(sorted((old, annotation.new_value)))
                pairs[pair][annotation.thread_id] = evidence
        elif annotation.field == "cleaned_body":
            literal = _tail(annotation.old_value, annotation.new_value, RedactionPolicy())
            if literal:
                tails[literal][annotation.thread_id] = evidence
    proposals: list[Proposal] = []
    minimum = settings.suggestion_min_support
    for (kind, target, value), threads in votes.items():
        labels: dict[str, list[dict]] = defaultdict(list)
        for label, evidence in threads.values():
            labels[label].append(evidence)
        for label, evidence in labels.items():
            if (
                len(evidence) >= minimum
                and len(evidence) / len(threads) >= settings.suggestion_min_agreement
            ):
                payload = {
                    "target": target,
                    "value": value,
                    "action" if kind == "domain_filter" else "category": label,
                }
                proposals.append(Proposal(kind, payload, evidence))
    for literal, evidence in tails.items():
        if len(evidence) >= minimum:
            proposals.append(
                Proposal("cleaning_rule", {"literal": literal}, list(evidence.values()))
            )
    for pair, evidence in pairs.items():
        if len(evidence) >= minimum:
            rule = " ".join(f"For {code}: {categories[code] or code}." for code in pair)
            rule += " Base the distinction on the customer's actual request, not sender identity."
            proposals.append(
                Proposal(
                    "distinction", {"categories": list(pair), "rule": rule}, list(evidence.values())
                )
            )
    return sorted(proposals, key=lambda p: p.key)


def mine_suggestions(
    session: Session, settings: Settings, *, now: datetime | None = None, user_id: int | None = None
) -> dict[str, int]:
    lock_confirmation_changes(session)
    now = now or datetime.now(UTC)
    proposals = collect_proposals(session, settings, now)
    existing = {s.proposal_hash: s for s in session.scalars(select(Suggestion))}
    keys = {p.key for p in proposals}
    counts = {"created": 0, "refreshed": 0, "stale": 0}
    for key, row in existing.items():
        if row.status == "pending" and key not in keys:
            row.status = "stale"
            counts["stale"] += 1
    for proposal in proposals:
        row = existing.get(proposal.key)
        if row is not None and row.status in {"accepted", "rejected", "revoked"}:
            continue
        if row is None:
            row = Suggestion(
                kind=proposal.kind, proposal_hash=proposal.key, payload=proposal.payload
            )
            session.add(row)
            counts["created"] += 1
        else:
            counts["refreshed"] += 1
        row.evidence = proposal.evidence
        row.support_count = len(proposal.evidence)
        row.status = "pending"
        row.window_start = now - timedelta(days=settings.suggestion_lookback_days)
        row.window_end = now
        row.refreshed_at = now
    session.flush()
    logger.info("suggestions_mined", user_id=user_id, **counts)
    return counts


def _get(session: Session, suggestion_id: int) -> Suggestion:
    lock_confirmation_changes(session)
    row = session.get(Suggestion, suggestion_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return row


def accept_suggestion(
    session: Session,
    suggestion_id: int,
    *,
    settings: Settings,
    user_id: int,
    rule: str | None = None,
    note: str | None = None,
) -> Suggestion:
    row = _get(session, suggestion_id)
    if row.status == "accepted" and (rule is None or row.accepted_payload.get("rule") == rule):
        return row
    if row.status in {"accepted", "rejected", "revoked"}:
        raise conflict("suggestion_already_decided")
    if rule is not None and row.kind != "distinction":
        raise conflict("suggestion_rule_not_editable")
    now = datetime.now(UTC)
    proposal = next(
        (p for p in collect_proposals(session, settings, now) if p.key == row.proposal_hash),
        None,
    )
    if proposal is None:
        raise conflict("suggestion_evidence_stale")
    ensure_active(session, settings)
    state = session.get_one(ConfigState, 1)
    previous = session.get_one(EffectiveConfig, state.candidate_id or state.active_id)
    payload = copy.deepcopy(row.payload)
    if rule is not None:
        payload["rule"] = rule
    if row.kind == "domain_filter":
        action, domain = payload["action"], payload["value"]
        opposite = "allowed_domains" if action == "block" else "blocked_domains"
        working = working_snapshot(session, settings)
        if domain in working["filters"][opposite] or (
            action == "block"
            and any(domain == d or domain.endswith("." + d) for d in working["company_domains"])
        ):
            raise conflict("suggestion_filter_conflict")
        present = session.scalar(
            select(FilterEntry).where(
                FilterEntry.action == FilterAction(action),
                FilterEntry.target == FilterTarget.DOMAIN,
                FilterEntry.value == domain,
            )
        )
        env_values = settings.blocked_domains if action == "block" else settings.allowed_domains
        if present is None and domain not in env_values:
            entry = FilterEntry(
                action=FilterAction(action),
                target=FilterTarget.DOMAIN,
                value=domain,
                created_by_id=user_id,
            )
            session.add(entry)
            session.flush()
            row.filter_entry_id = entry.id
        session.flush()
    snapshot = working_snapshot(session, settings)
    snapshot["example_set_version_id"] = previous.example_set_version_id
    snapshot["embedding"] = previous.snapshot["embedding"]
    apply_rule(snapshot, row.kind, payload)
    candidate = save_snapshot(session, snapshot, user_id=user_id)
    state.candidate_id = candidate.id if candidate.id != state.active_id else None
    row.status = "accepted"
    row.accepted_payload = payload
    row.effective_config_id = candidate.id
    row.decided_by_id = user_id
    row.decided_at = datetime.now(UTC)
    row.decision_note = note
    row.evidence = proposal.evidence
    row.support_count = len(proposal.evidence)
    row.window_start = now - timedelta(days=settings.suggestion_lookback_days)
    row.window_end = now
    row.refreshed_at = now
    session.flush()
    logger.info(
        "suggestion_accepted",
        suggestion_id=row.id,
        user_id=user_id,
        effective_config_id=candidate.id,
        kind=row.kind,
    )
    return row


def reject_suggestion(
    session: Session, suggestion_id: int, *, user_id: int, note: str | None = None
) -> Suggestion:
    row = _get(session, suggestion_id)
    if row.status == "rejected":
        return row
    if row.status in {"accepted", "revoked"}:
        raise conflict("suggestion_already_decided")
    row.status = "rejected"
    row.decided_by_id = user_id
    row.decided_at = datetime.now(UTC)
    row.decision_note = note
    session.flush()
    logger.info("suggestion_rejected", suggestion_id=row.id, user_id=user_id, kind=row.kind)
    return row


def revoke_suggestion(
    session: Session,
    suggestion_id: int,
    *,
    settings: Settings,
    user_id: int,
    note: str | None = None,
) -> Suggestion:
    """Take an accepted rule out of the working copy and rebuild the candidate without it.

    Only the list entry this acceptance added is deleted; one that was there before stays.
    A rule already in the active configuration stays there until a candidate is activated.
    """
    row = _get(session, suggestion_id)
    if row.status == "revoked":
        return row
    if row.status != "accepted":
        raise conflict("suggestion_not_accepted")
    ensure_active(session, settings)
    state = session.get_one(ConfigState, 1)
    previous = session.get_one(EffectiveConfig, state.candidate_id or state.active_id)
    if row.filter_entry_id is not None:
        entry = session.get(FilterEntry, row.filter_entry_id)
        if entry is not None:
            session.delete(entry)
        row.filter_entry_id = None
    row.status = "revoked"
    row.revoked_by_id = user_id
    row.revoked_at = datetime.now(UTC)
    row.revocation_note = note
    session.flush()
    snapshot = working_snapshot(session, settings)
    snapshot["example_set_version_id"] = previous.example_set_version_id
    snapshot["embedding"] = previous.snapshot["embedding"]
    candidate = save_snapshot(session, snapshot, user_id=user_id)
    state.candidate_id = candidate.id if candidate.id != state.active_id else None
    session.flush()
    logger.info(
        "suggestion_revoked",
        suggestion_id=row.id,
        user_id=user_id,
        kind=row.kind,
        effective_config_id=candidate.id,
    )
    return row
