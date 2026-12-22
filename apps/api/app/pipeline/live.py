"""Run both classifiers on one immutable input. Only the calling thread touches SQL."""

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import structlog
from sqlalchemy.orm import Session

from app.learning.retrieval import retrieve_examples, used_record
from app.llm import (
    CategoryInput,
    ClassificationRequest,
    LLMClient,
    LLMError,
    TokenLimitExceeded,
    classify,
)
from app.models import Classification, EffectiveConfig, Message, Thread
from app.models.category import UNCLASSIFIED_CODE
from app.pipeline.classify import (
    ClassificationPolicy,
    ClassificationReport,
    _message_input,
    _prompt_example,
    _store,
    is_cached,
)
from app.pipeline.coordination import coordinate
from app.pipeline.license import record_decision
from app.pipeline.predictions import PredictionLog
from app.pipeline.workflow_config import Workflows
from app.pipeline.workflows import (
    decision,
    license_prediction,
    platform_prediction,
    platform_scores,
)

logger = structlog.get_logger(__name__)


def run_workflows(
    session: Session,
    thread: Thread,
    customer: list[Message],
    *,
    effective: EffectiveConfig,
    client: LLMClient,
    policy: ClassificationPolicy,
    offered: tuple[CategoryInput, ...],
    category_ids: Mapping[str, int],
    report: ClassificationReport,
    embedder: Any,
) -> None:
    latest = customer[-1]
    previous = thread.license_decision
    platform_pending = not is_cached(thread.classification, thread.messages, customer)
    # A cached historical classification alone must never cause a retroactive task.
    license_pending = (
        platform_pending and (previous is None or previous.message_id != latest.id)
    ) or (previous is not None and previous.status == "failed")
    if not platform_pending and not license_pending:
        report.cached += 1
        return
    retained = [m for m in customer if m.bodies_expired_at is None]
    if latest.bodies_expired_at is not None or any(m.cleaned_body is None for m in retained):
        report.uncleaned += 1
        if previous and previous.status == "pending" and previous.message_id != latest.id:
            record_decision(session, thread, latest.id, effective.id, None)
        return
    workflows = Workflows.model_validate(effective.snapshot["workflows"])
    request = ClassificationRequest(
        subject=thread.subject,
        thread_key=str(thread.id),
        categories=offered,
        messages=tuple(_message_input(m) for m in retained),
        incomplete_history=len(retained) < len(customer),
        processing_config=effective.snapshot,
    )
    row = thread.classification
    locked = row is not None and "category" in (row.locked_fields or ())
    prediction = None
    if (
        not locked
        and row is not None
        and row.effective_config_id == effective.id
        and row.platform_result
        and (
            row.platform_result.get("summary_pending_for") == latest.id
            or (not platform_pending and row.classified_message_id == latest.id)
        )
    ):
        # A summary or License retry can reuse the successful platform call.
        prediction = dict(row.platform_result)
        prediction.pop("summary_pending_for", None)

    history = PredictionLog(
        thread_id=thread.id, message_id=latest.id, effective_config_id=effective.id, source="live"
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = (
            executor.submit(license_prediction, workflows.license, request, client)
            if license_pending
            else None
        )
        if platform_pending and not locked and prediction is None:
            try:
                prediction, usage = platform_prediction(
                    workflows.platform, request, client, history
                )
                report.usage += usage
            except Exception as exc:
                if isinstance(exc, TokenLimitExceeded):
                    report.budget_exhausted = True
                report.failed += 1
                logger.warning("platform_failed", thread_id=thread.id, error=type(exc).__name__)
        if future is not None:
            try:
                result, usage = future.result()
                report.usage += usage
                report.license_classified += 1
            except Exception as exc:
                result = None
                report.license_failed += 1
                logger.warning("license_failed", thread_id=thread.id, error=type(exc).__name__)
            else:
                history.record("license", result)
            previous = record_decision(session, thread, latest.id, effective.id, result)

    session.add_all(history.rows)
    if prediction is not None:
        # Revalidate cached coordination too. A retry may no longer have a
        # matching, accepted License decision for this message and snapshot.
        license_result = None
        if (
            previous is not None
            and previous.message_id == latest.id
            and previous.effective_config_id == effective.id
            and previous.status in {"pending", "dispatched"}
        ):
            license_result = previous.details
        prediction = coordinate(prediction, license_result, request, workflows.platform)
        if not platform_pending and "coordinated_code" not in prediction:
            return
    elif not (locked and platform_pending):
        return
    try:
        _platform(
            session,
            thread,
            retained,
            request,
            prediction,
            effective,
            client,
            policy,
            category_ids,
            report,
            embedder,
        )
    except Exception as exc:
        if isinstance(exc, TokenLimitExceeded):
            report.budget_exhausted = True
        report.failed += 1
        logger.warning("platform_failed", thread_id=thread.id, error=type(exc).__name__)


def _platform(
    session: Session,
    thread: Thread,
    customer: list[Message],
    request: ClassificationRequest,
    prediction: dict[str, Any] | None,
    effective: EffectiveConfig,
    client: LLMClient,
    policy: ClassificationPolicy,
    category_ids: Mapping[str, int],
    report: ClassificationReport,
    embedder: Any,
) -> None:
    row = thread.classification
    if prediction is None:
        assert row is not None and "category" in row.locked_fields
        code = next((k for k, v in category_ids.items() if v == row.category_id), UNCLASSIFIED_CODE)
        decided = (code, float(row.confidence or 0), bool(row.is_marketing))
    else:
        decided = decision(prediction)

    version = effective.example_set_version_id
    recent = customer[-policy.max_messages :]
    retrieved = (
        retrieve_examples(
            session,
            thread=thread,
            messages=recent,
            version_id=version,
            snapshot=effective.snapshot,
            embedder=embedder,
        )
        if version is not None
        else []
    )
    if client.provider != effective.snapshot["model"]["llm_provider"]:
        raise LLMError("client provider does not match active configuration")
    summary = request.model_copy(
        update={
            "messages": request.messages[-policy.max_messages :],
            "examples": tuple(_prompt_example(item) for item in retrieved),
        }
    )
    failure = None
    try:
        result = classify(client, summary, decided=decided)
        report.usage += result.usage
    except LLMError as exc:
        if not prediction:
            raise
        result = None
        failure = exc
        prediction["summary_pending_for"] = customer[-1].id
    if row is None:
        row = Classification(thread_id=thread.id)
        session.add(row)
        thread.classification = row
    reasons = _store(
        row,
        result,
        customer[-1],
        category_ids,
        policy,
        scores=platform_scores(prediction) if prediction else None,
        platform=prediction,
    )
    row.examples_used = [used_record(item, version) for item in retrieved] if version else []
    row.effective_config_id = effective.id
    row.effective_config_hash = effective.content_hash
    if failure is not None:
        raise failure
    report.classified += 1
    report.thread_ids.append(thread.id)
    if reasons:
        report.needs_review += 1
        report.by_review_reason.update(reasons)
