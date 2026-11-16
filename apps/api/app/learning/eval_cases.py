"""Freeze a held-out confirmation into the smallest input the evaluation can rerun."""

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.errors import AppError
from app.learning.annotations import conflict
from app.learning.configs import config_hash
from app.learning.metrics import EvalReport, ScoredCase
from app.models import (
    Annotation,
    AnnotationConfirmation,
    Classification,
    EvalCase,
    EvalResult,
    EvalRun,
    Message,
)
from app.models.enums import SenderKind

logger = structlog.get_logger(__name__)


def freeze_eval_case(
    session: Session, confirmation_id: int, *, settings: Settings, strict: bool = True
) -> EvalCase | None:
    """Store the cleaned customer text and expected label. Example confirmations are ignored."""
    try:
        confirmation = session.get(AnnotationConfirmation, confirmation_id)
        if confirmation is None or not confirmation.active or confirmation.purpose != "eval_case":
            if strict and (confirmation is None or confirmation.purpose == "eval_case"):
                raise conflict("eval_case_required")
            return None
        existing = session.scalar(
            select(EvalCase).where(EvalCase.confirmation_id == confirmation.id)
        )
        if existing is not None:
            return existing
        annotation = session.get_one(Annotation, confirmation.annotation_id)
        messages = session.scalars(
            select(Message)
            .where(Message.thread_id == annotation.thread_id)
            .order_by(Message.internal_date, Message.dedup_key)
            .options(selectinload(Message.exclusion))
        ).all()
        customer = [
            message
            for message in messages
            if message.sender_kind == SenderKind.CUSTOMER and message.exclusion is None
        ][-settings.example_max_messages :]
        if not customer or any(message.cleaned_body is None for message in customer):
            raise conflict("eval_case_cleaned_input_required")
        text = _clip(
            "\n\n".join(message.cleaned_body or "" for message in customer),
            settings.example_max_chars,
        )
        if not text:
            raise conflict("eval_case_cleaned_input_required")
        classification = session.scalar(
            select(Classification).where(Classification.thread_id == annotation.thread_id)
        )
    except AppError as exc:
        if strict or exc.status_code != 409:
            raise
        logger.info(
            "eval_case_freeze_skipped",
            confirmation_id=confirmation_id,
            code=exc.details[0]["code"],
        )
        return None
    from app.models import Thread

    subject = session.get_one(Thread, annotation.thread_id).subject
    values = {
        "confirmation_id": confirmation.id,
        "thread_id": annotation.thread_id,
        "category": confirmation.category,
        "is_marketing": bool(classification.is_marketing) if classification else False,
        "subject": (subject or "")[:200] or None,
        "text": text,
    }
    case = EvalCase(**values, content_hash=config_hash(values))
    session.add(case)
    session.flush()
    logger.info(
        "eval_case_frozen",
        confirmation_id=confirmation.id,
        eval_case_id=case.id,
        category=case.category,
    )
    return case


def save_eval_run(
    session: Session,
    cases: list[tuple[EvalCase, ScoredCase]],
    report: EvalReport,
    *,
    effective_config_id: int | None = None,
    example_set_version_id: int | None = None,
) -> EvalRun:
    run = EvalRun(
        effective_config_id=effective_config_id,
        example_set_version_id=example_set_version_id,
        macro_f1=report.macro_f1,
        ad_false_kill_rate=report.ad_false_kill_rate,
        parsing_pass_rate=report.parsing_pass_rate,
        recall=report.recall,
        confusion=report.confusion,
        case_count=report.case_count,
    )
    session.add(run)
    session.flush()
    session.add_all(
        EvalResult(
            eval_run_id=run.id,
            eval_case_id=case.id,
            expected_category=scored.expected,
            predicted_category=scored.predicted,
            expected_marketing=scored.expected_marketing,
            predicted_marketing=scored.predicted_marketing,
            correct=scored.expected == scored.predicted,
        )
        for case, scored in cases
    )
    session.flush()
    return run


def _clip(value: str, limit: int) -> str:
    return value.strip()[:limit]
