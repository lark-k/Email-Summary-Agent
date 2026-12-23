"""Side-effect-free classification shared by the worker, evaluation and reruns."""

import re
from collections import Counter
from dataclasses import replace
from typing import Any

import structlog

from app.llm import (
    ClassificationRequest,
    ClassificationResult,
    ClassifierError,
    LLMClient,
    TokenLimitExceeded,
    TokenUsage,
    classify,
)
from app.pipeline.coordination import category_code, coordinate
from app.pipeline.inference import OTHER, infer, ranked
from app.pipeline.predictions import PredictionLog
from app.pipeline.workflow_config import License, Platform, Workflow, Workflows

logger = structlog.get_logger(__name__)
Prediction = dict[str, Any]


def predict(
    task: str,
    policy: Workflow,
    request: ClassificationRequest,
    client: LLMClient,
) -> tuple[Prediction, TokenUsage]:
    """Use only models and raw scores from the requested workflow."""
    results: list[Prediction] = []
    usage = TokenUsage()
    for index, model in enumerate(policy.models):
        shortlist = None
        if policy.strategy == "top3" and index == 1:
            shortlist = ranked(results[0]["scores"])[:3]
        try:
            result, cost = infer(task, model, client, request, shortlist)
        except Exception as exc:
            logger.warning(
                "prediction_failed",
                workflow=task,
                provider=model.provider,
                error=type(exc).__name__,
            )
            if index == 0 and policy.strategy == "fallback":
                continue
            if isinstance(exc, TokenLimitExceeded):
                raise
            raise ClassifierError("prediction_failed") from None
        usage += cost
        results.append(result)
        if policy.strategy == "fallback":
            break

    chosen = results[0]
    reasons: list[str] = ["incomplete_history"] if request.incomplete_history else []
    if policy.strategy == "vote":
        winner, count = Counter(p["code"] for p in results).most_common(1)[0]
        if count < 2:
            reasons.append("no_majority")
            chosen = {**chosen, "code": OTHER}
        else:
            chosen = next(p for p in results if p["code"] == winner)
    if policy.strategy == "top3" and results[1]["code"] != chosen["code"]:
        # A reranker must not promote an uncertain case into an automatic dispatch.
        reasons.append("top3_disagreement")
    decision = {**chosen, "reasons": reasons}
    if len(results) > 1:
        decision["members"] = results
    return decision, usage


def platform_prediction(
    policy: Platform,
    request: ClassificationRequest,
    client: LLMClient,
    history: PredictionLog | None = None,
) -> tuple[Prediction, TokenUsage]:
    result, usage = predict("platform", policy, request, client)
    return apply_platform_policy(policy, request, result, history), usage


def apply_platform_policy(
    policy: Platform,
    request: ClassificationRequest,
    result: Prediction,
    history: PredictionLog | None = None,
) -> Prediction:
    """Apply the same admission rules to live and replayed classifier evidence."""
    reasons = result["reasons"]
    code = result["code"]
    if code not in {c.code for c in request.categories}:
        code = OTHER
        reasons.append("inactive_category")
    if result["fit"] < policy.fit_threshold:
        code = OTHER
    if code in policy.review:
        reasons.append("manual_review")
    if result["provider"] == "f94":
        if code == OTHER and result["low_match"]:
            if result["sample"] < policy.sample_rate:
                reasons.append("low_match_sample")
        elif not result["automatic"] or code == OTHER:
            reasons.append("insufficient_evidence")
        threshold = policy.thresholds.get(code) if code != OTHER else None
    else:
        threshold = policy.thresholds.get(code, 0.7)
        if code == OTHER:
            reasons.append("insufficient_evidence")
    if threshold is not None and result["scores"].get(code, 0) < threshold:
        reasons.append("below_threshold")
    result["automatic"] = not reasons and code != OTHER
    # Preserve the model label even if the fit or active-catalog gate abstains.
    if history is not None:
        history.record("platform", result)
    result["code"] = code
    return result


def license_prediction(
    policy: License,
    request: ClassificationRequest,
    client: LLMClient,
) -> tuple[Prediction, TokenUsage]:
    result, usage = predict("license", policy, request, client)
    return apply_license_policy(policy, request, result), usage


def apply_license_policy(
    policy: License, request: ClassificationRequest, result: Prediction
) -> Prediction:
    code = result["code"]
    reasons = result["reasons"]
    if code in policy.review:
        reasons.append("manual_review")
    if code != OTHER:
        score = result["scores"][code]
        minimum = (
            policy.thresholds.get(code)
            if result["provider"] == "f94"
            else policy.probability_thresholds.get(code, 0.7)
        )
        if minimum is not None and score < minimum:
            reasons.append("below_threshold")
        text = "\n".join([request.subject or "", *(m.text for m in request.messages)])
        if code == "renew" and re.search(r"\binvoic(?:e|es|ing)\b|发票|开票", text, re.I):
            reasons.append("invoice_or_renewal")
        if code == "reset" and (
            not re.search(
                r"licen[cs]e|activat|binding|device|serial|授权|许可|激活|绑定|设备", text, re.I
            )
            or re.search(r"password|密码", text, re.I)
        ):
            reasons.append("reset_target")
    return result


def platform_scores(prediction: Prediction) -> list[dict[str, Any]]:
    values = prediction["scores"]
    return [{"code": k, "probability": values[k]} for k in ranked(values) if k != OTHER]


def decision(prediction: Prediction) -> tuple[str, float, bool]:
    # The summary contract requires a number. Use only the original platform
    # probability for this class, never a License logit or another class's score.
    scores = prediction["scores"]
    code = category_code(prediction)
    return code, scores.get(code, max(scores.values())), bool(prediction.get("is_marketing"))


def preview(
    request: ClassificationRequest,
    client: LLMClient,
    workflows: Workflows,
    history: PredictionLog | None = None,
) -> ClassificationResult:
    """Run both models for an evaluation or proposal, without any queue or session."""
    platform, first = platform_prediction(workflows.platform, request, client, history)
    license_result, second = license_prediction(workflows.license, request, client)
    if history is not None:
        history.record("license", license_result)
    platform = coordinate(platform, license_result, request, workflows.platform)
    limit = (request.processing_config or {}).get("classification", {}).get("max_messages", 10)
    summary = request.model_copy(update={"messages": request.messages[-limit:]})
    result = classify(client, summary, decided=decision(platform))
    return replace(
        result,
        category_scores=tuple(platform_scores(platform)),
        predictions={"platform": platform, "license": license_result},
        usage=result.usage + first + second,
    )
