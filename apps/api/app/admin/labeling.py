"""Minimal reading context shared by the two authorized labeling views."""

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Classification, LicenseDecision, Message, ModelPrediction
from app.models.enums import CategoryCode, ResultSource, SenderKind
from app.pipeline.workflow_config import LICENSE_LABELS


class Turn(BaseModel):
    id: int
    internal_date: datetime
    sender_kind: SenderKind | None
    cleaned_body: str | None


class AdminTurn(Turn):
    from_name: str | None


class Prediction(BaseModel):
    code: str
    scores: dict[str, float]
    unit: Literal["decision", "probability"]


class Predictions(BaseModel):
    platform: Prediction | None = None
    license: Prediction | None = None


class LabelConversation(BaseModel):
    subject: str | None
    messages: list[AdminTurn]
    predictions: Predictions


def retained_turns(thread_id: int):
    return (
        select(Message.id, Message.internal_date, Message.sender_kind, Message.cleaned_body)
        .where(Message.thread_id == thread_id, ~Message.exclusion.has())
        .order_by(Message.internal_date, Message.id)
    )


def _prediction(workflow: str, data: dict | None) -> Prediction | None:
    if not isinstance(data, dict):
        return None
    license_line = workflow == "license"
    allowed = LICENSE_LABELS.keys() if license_line else set(CategoryCode)
    # A manual License review overwrites code and saves the original suggestion.
    code = data.get("suggested" if license_line and data.get("reviewed") else "code")
    if not isinstance(code, str) or code not in allowed:
        return None
    decision = license_line and data.get("provider") == "f94"
    scores = data.get("scores")
    # Keep the same projection for current and historical data. Do not pass
    # through workflow diagnostics, downstream payloads or arbitrary JSON keys.
    clean = {}
    if isinstance(scores, dict):
        for key, value in scores.items():
            if key not in allowed or isinstance(value, bool) or not isinstance(value, int | float):
                continue
            if math.isfinite(value) and (decision or 0 <= value <= 1):
                clean[key] = value
    return Prediction(code=code, scores=clean, unit="decision" if decision else "probability")


def predictions(session: Session, thread_id: int, turns: Sequence[Turn]) -> Predictions:
    """Match only the latest retained customer input, including after thread merges."""
    message_id = next((m.id for m in reversed(turns) if m.sender_kind == SenderKind.CUSTOMER), None)
    if message_id is None:
        return Predictions()

    live = (
        select(
            ModelPrediction.workflow,
            ModelPrediction.predicted_category,
            ModelPrediction.provider,
            ModelPrediction.scores,
            func.row_number()
            .over(
                partition_by=ModelPrediction.workflow,
                order_by=(ModelPrediction.created_at.desc(), ModelPrediction.id.desc()),
            )
            .label("position"),
        )
        .where(ModelPrediction.message_id == message_id, ModelPrediction.source == "live")
        .subquery()
    )
    results = {
        row.workflow: _prediction(
            row.workflow,
            {"code": row.predicted_category, "provider": row.provider, "scores": row.scores},
        )
        for row in session.execute(select(live).where(live.c.position == 1))
    }
    # Older installations have only the per-line snapshots. An applied
    # reprocessing result also lives here, unlike a preview or an evaluation.
    snapshot = session.execute(
        select(Classification.source, Classification.platform_result).where(
            Classification.thread_id == thread_id,
            Classification.classified_message_id == message_id,
        )
    ).one_or_none()
    if snapshot and (snapshot.source == ResultSource.REPROCESS or "platform" not in results):
        results["platform"] = _prediction("platform", snapshot.platform_result)
    if "license" not in results:
        details = session.scalar(
            select(LicenseDecision.details).where(
                LicenseDecision.thread_id == thread_id, LicenseDecision.message_id == message_id
            )
        )
        results["license"] = _prediction("license", details)

    return Predictions(platform=results.get("platform"), license=results.get("license"))
