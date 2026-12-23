"""Resumable per-workflow classifier runs. Only the owning thread touches the session."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.learning.datasets import Line, restriction_filter
from app.learning.eval_cases import eval_posts
from app.learning.evaluation_cohort import input_hash, scoring_config
from app.learning.model_scoring import Decision, score
from app.learning.restrictions import Restrictions
from app.llm import ClassifierError
from app.models import (
    AnnotationConfirmation,
    EvalCase,
    ModelEvaluation,
    ModelEvaluationItem,
    ModelPrediction,
)
from app.pipeline.inference import fitted_prediction
from app.pipeline.predictions import PredictionLog

logger = structlog.get_logger(__name__)


def interrupt_abandoned(session: Session) -> None:
    """The console's ThreadRunner belongs to this API process. Keep every checkpoint."""
    session.execute(
        update(ModelEvaluation)
        .where(ModelEvaluation.status == "running")
        .values(status="interrupted", reason="process_interrupted", finished_at=datetime.now(UTC))
    )


def lock_job(session: Session, job_id: int, *, read: bool = False) -> ModelEvaluation | None:
    """A short shared lock keeps the batch breakdown and its totals at one checkpoint."""
    return session.scalar(
        select(ModelEvaluation)
        .where(ModelEvaluation.id == job_id)
        .with_for_update(of=ModelEvaluation, read=read)
        .execution_options(populate_existing=True)
    )


def stop(job: ModelEvaluation, status: str, reason: str | None = None) -> None:
    job.status = status
    job.reason = reason
    job.finished_at = datetime.now(UTC)


@dataclass(frozen=True)
class Call:
    thread_id: int
    subject: str
    posts: list[str]


@dataclass(frozen=True)
class Outcome:
    thread_id: int
    prediction: dict[str, Any] | None = None
    error: str | None = None


def _inputs(session: Session, job: ModelEvaluation) -> list[Call | Outcome]:
    item = ModelEvaluationItem
    blocked = restriction_filter(Restrictions.load(session), item.thread_id)
    rows = session.execute(
        select(item, EvalCase, input_hash(), AnnotationConfirmation.active, blocked)
        .outerjoin(EvalCase, EvalCase.id == item.eval_case_id)
        .outerjoin(AnnotationConfirmation, AnnotationConfirmation.id == item.confirmation_id)
        .where(
            item.evaluation_id == job.id,
            item.batch_number == job.current_batch,
            item.prediction_id.is_(None),
        )
        .order_by(item.position)
        .limit(job.concurrency)
        .execution_options(populate_existing=True)
    )
    calls = []
    for pinned, case, digest, active, restricted in rows:
        if restricted:
            calls.append(Outcome(pinned.thread_id, error="content_restricted"))
        elif (
            not active
            or case is None
            or case.disabled_at is not None
            or case.confirmation_id != pinned.confirmation_id
            or case.thread_id != pinned.thread_id
            or digest != pinned.input_hash
        ):
            calls.append(Outcome(pinned.thread_id, error="evaluation_input_changed"))
        else:
            calls.append(Call(pinned.thread_id, case.subject or "", eval_posts(case)))
    return calls


def _predict(call: Call | Outcome, line: Line, version: str, endpoint: str) -> Outcome:
    if isinstance(call, Outcome):
        return call
    try:
        result = fitted_prediction(
            line,
            version,
            subject=call.subject,
            thread_key=str(call.thread_id),
            posts=[{"opening": part, "attachments": []} for part in call.posts],
            endpoint=endpoint,
            registered=True,
            include_first_scores=True,
        )
        if line == "platform" and "first_automatic" not in result:
            return Outcome(call.thread_id, error="classifier_incompatible")
        return Outcome(call.thread_id, prediction=result)
    except ClassifierError as exc:
        reason = "wrong_model" if str(exc) == "wrong_model" else "invalid_prediction"
    except Exception as exc:
        # Validation and transport exceptions can contain request data. Keep only the type.
        logger.warning("model_evaluation_call_failed", workflow=line, error=type(exc).__name__)
        reason = "prediction_failed"
    return Outcome(call.thread_id, error=reason)


def _report(session: Session, job: ModelEvaluation) -> dict:
    item, prediction = ModelEvaluationItem, ModelPrediction
    rows = session.execute(
        select(
            item.expected,
            prediction.predicted_category,
            prediction.automatic,
            item.first_category,
            item.first_automatic,
            item.updates,
        )
        .join(prediction, prediction.id == item.prediction_id)
        .where(
            item.evaluation_id == job.id,
            item.position.is_not(None),
            prediction.workflow == job.bundle.business_line,
            prediction.model_version == job.bundle.sha256,
            prediction.source == "eval",
            prediction.confirmation_id == item.confirmation_id,
        )
        .order_by(item.position)
    )
    decisions = [Decision(*row) for row in rows]
    if len(decisions) != job.eligible:
        raise ValueError("Incomplete classifier evidence")
    return score(job.bundle.business_line, decisions)


def _checkpoint(session: Session, job: ModelEvaluation, outcomes: list[Outcome]) -> None:
    item = ModelEvaluationItem
    pending = session.scalars(
        select(item).where(
            item.evaluation_id == job.id,
            item.thread_id.in_([result.thread_id for result in outcomes]),
            item.prediction_id.is_(None),
        )
    )
    by_thread = {row.thread_id: row for row in pending}
    saved = []
    failure = None
    for result in outcomes:
        row = by_thread.get(result.thread_id)
        if row is None:
            continue
        row.failure = result.error
        if result.error:
            failure = failure or result.error
            continue
        data = result.prediction
        line = job.bundle.business_line
        reasons = []
        if line == "platform":
            row.first_category = data["first"]
            row.first_automatic = data["first_automatic"]
            row.platform_evidence = {
                key: data[key]
                for key in ("first_scores", "fit", "low_match", "sample")
                if key in data
            }
            row.updates = len(data["updates"])
            if not data["automatic"] and not data["low_match"]:
                reasons.append("insufficient_evidence")
        log = PredictionLog(
            thread_id=row.thread_id,
            source="eval",
            confirmation_id=row.confirmation_id,
            effective_config_id=None,
        )
        log.record(
            line, {**data, "provider": "f94", "model": job.bundle.sha256, "reasons": reasons}
        )
        prediction = log.rows[0]
        session.add(prediction)
        saved.append((row, prediction))
    session.flush()
    for row, prediction in saved:
        row.prediction_id = prediction.id
    job.completed += len(saved)
    session.flush()
    if failure:
        stop(job, "failed", failure)
    elif job.completed == job.eligible:
        job.report = _report(session, job)
        stop(job, "completed")
    elif job.completed == job.current_batch * job.batch_size:
        job.current_batch += 1


def run(job_id: int, attempt: int, endpoint: str) -> Callable[[Session], None]:
    """Commit successful siblings even if one call fails. Never span batches in a wave."""

    def work(session: Session) -> None:
        try:
            job = session.get_one(ModelEvaluation, job_id)
            line, version = job.bundle.business_line, job.bundle.sha256
            if job.scoring_config != scoring_config(job.bundle):
                raise ValueError("Incompatible evaluation configuration")
            with ThreadPoolExecutor(max_workers=job.concurrency) as pool:
                while True:
                    job = lock_job(session, job_id)
                    if job.status != "running" or job.attempt != attempt:
                        session.rollback()
                        return
                    calls = _inputs(session, job)
                    if not calls:
                        raise ValueError("Missing pending cases")
                    # No database transaction, ORM object or session in a classifier call.
                    session.commit()
                    outcomes = list(
                        pool.map(lambda call: _predict(call, line, version, endpoint), calls)
                    )
                    job = lock_job(session, job_id)
                    if job.status != "running" or job.attempt != attempt:
                        session.rollback()
                        return
                    _checkpoint(session, job, outcomes)
                    done = job.status != "running"
                    session.commit()
                    if done:
                        return
        except Exception as exc:
            session.rollback()
            job = lock_job(session, job_id)
            if job and job.status == "running" and job.attempt == attempt:
                stop(job, "failed", "evaluation_failed")
                session.commit()
            logger.error("model_evaluation_failed", job_id=job_id, error=type(exc).__name__)

    return work
