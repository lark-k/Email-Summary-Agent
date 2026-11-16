"""Compose approved rules into the editable pipeline; frozen snapshots stay untouched."""

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm.prompt import PromptRules
from app.models import Suggestion


def apply_rule(snapshot: dict[str, Any], kind: str, payload: dict[str, Any]) -> None:
    pipeline = snapshot["pipeline"]
    prompt = pipeline["prompt_rules"]
    if kind == "category_hint":
        hints = prompt.setdefault("category_hints", [])
        hints[:] = [
            h for h in hints if (h["target"], h["value"]) != (payload["target"], payload["value"])
        ]
        hints.append(dict(payload))
    elif kind == "distinction":
        rules = prompt.setdefault("distinctions", [])
        rules[:] = [r for r in rules if set(r["categories"]) != set(payload["categories"])]
        rules.append(dict(payload))
    elif kind == "cleaning_rule":
        pattern = _cleaning_pattern(payload)
        rules = pipeline["cleaning_rules"]["disclaimer_starts"]
        if pattern not in rules:
            rules.append(pattern)
    PromptRules.model_validate(prompt)


def rule_in_snapshot(snapshot: dict[str, Any], kind: str, payload: dict[str, Any]) -> bool:
    """Whether the snapshot already carries this accepted rule."""
    pipeline = snapshot["pipeline"]
    prompt = pipeline["prompt_rules"]
    if kind == "category_hint":
        return dict(payload) in prompt.get("category_hints", [])
    if kind == "distinction":
        return dict(payload) in prompt.get("distinctions", [])
    if kind == "cleaning_rule":
        return _cleaning_pattern(payload) in pipeline["cleaning_rules"]["disclaimer_starts"]
    listed = "blocked_domains" if payload["action"] == "block" else "allowed_domains"
    return payload["value"] in snapshot["filters"][listed]


def _cleaning_pattern(payload: dict[str, Any]) -> dict[str, Any]:
    # Literal, whole-line matching only: mail text never becomes an executable regex.
    return {
        "pattern": "^" + re.escape(payload["literal"]) + "$",
        "flags": int(re.IGNORECASE | re.UNICODE),
    }


def apply_accepted_rules(session: Session, snapshot: dict[str, Any]) -> None:
    for row in session.scalars(
        select(Suggestion)
        .where(Suggestion.status == "accepted", Suggestion.kind != "domain_filter")
        .order_by(Suggestion.decided_at, Suggestion.id)
    ):
        apply_rule(snapshot, row.kind, row.accepted_payload)
