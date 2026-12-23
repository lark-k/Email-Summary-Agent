"""Model adapters. Output contains scores and model identity, never the input text."""

import json
import math
import re
from typing import Any

import httpx2
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from app.core.config import get_settings
from app.llm import CategoryInput, ClassificationRequest, ClassifierError, LLMClient, TokenUsage
from app.llm.fake import MARKETING, FakeLLM
from app.models.enums import CategoryCode
from app.pipeline.workflow_config import LICENSE_LABELS, Model, Probability

OTHER = "unclassified"


class PlatformOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str
    scores: dict[str, Probability]
    fit: Probability
    automatic: bool
    low_match: bool
    sample: Probability
    first: str
    first_automatic: bool | None = None  # Older runtimes can still serve live traffic.
    first_scores: dict[str, Probability] | None = None
    updates: list[int]


class LicenseOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str
    initial: str
    scores: dict[str, FiniteFloat]
    pairs: dict[str, FiniteFloat]
    specialists: dict[str, FiniteFloat]


class Distribution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scores: dict[str, Probability] = Field(min_length=1)


def ranked(scores: dict[str, float]) -> list[str]:
    return sorted(scores, key=lambda code: (-scores[code], code))


def _local(
    route: str, version: str, *, endpoint: str | None = None, **payload: Any
) -> dict[str, Any]:
    # The endpoint belongs to the deployment, never to an editable snapshot or mail.
    url = (endpoint or get_settings().classification_url or "http://classifiers:8090").rstrip("/")
    with httpx2.Client(timeout=120, trust_env=False) as client:
        response = client.post(f"{url}/{route}", json={"version": version, **payload})
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict) or data.pop("version", None) != version:
        raise ClassifierError("wrong_model")
    return data


def fitted_prediction(
    task: str,
    version: str,
    *,
    subject: str,
    thread_key: str | None,
    posts: list[dict[str, Any]],
    endpoint: str | None = None,
    registered: bool = False,
    include_first_scores: bool = False,
) -> dict[str, Any]:
    """Validate one local classifier response, including its echoed bundle digest."""

    def classify(doc: dict) -> dict:
        options = (
            {"include_first_scores": True} if task == "platform" and include_first_scores else {}
        )
        return _local(task, version, input=doc, endpoint=endpoint, registered=registered, **options)

    if task == "platform":
        doc = {
            "subject": subject,
            "key": thread_key,
            "messages": posts,
        }
        result = PlatformOutput.model_validate(classify(doc))
        codes = {c.value for c in CategoryCode}
        if (
            result.code not in codes
            or result.first not in codes
            or set(result.scores) != codes - {OTHER}
            or not math.isclose(sum(result.scores.values()), 1, abs_tol=1e-5)
            or (
                result.first_scores is not None
                and (
                    set(result.first_scores) != codes - {OTHER}
                    or not math.isclose(sum(result.first_scores.values()), 1, abs_tol=1e-5)
                )
            )
            or len(result.updates) != len(posts) - 1
            or (result.automatic and result.code == OTHER)
            or (result.first_automatic and result.first == OTHER)
        ):
            raise ClassifierError("invalid_platform_result")
        return result.model_dump(exclude_none=True)
    license_doc = {
        "subject": subject,
        "opening": posts[0]["opening"],
        "replies": [m["opening"] for m in posts[1:]],
    }
    decision = LicenseOutput.model_validate(classify(license_doc))
    if (
        decision.code not in LICENSE_LABELS
        or decision.initial not in LICENSE_LABELS
        or set(decision.scores) != set(LICENSE_LABELS)
        or set(decision.pairs) != {"renew", "trial"}
        or set(decision.specialists) != {"invoices", "bill_topic", "technical", "trial"}
    ):
        raise ClassifierError("invalid_license_result")
    return decision.model_dump()


def _llm(
    model: Model, client: LLMClient, request: ClassificationRequest, labels: dict[str, str]
) -> tuple[dict[str, Any], str, TokenUsage]:
    config = request.processing_config or {}
    pipeline = config["pipeline"]
    if client.provider != config["model"]["llm_provider"]:
        raise ClassifierError("wrong_provider")
    rules = {
        "instructions": model.prompt or "Identify the customer's current request.",
    }
    contract = {
        **pipeline["prompt_contract"],
        "output_format": (
            'Return only a JSON object with a single key "scores". Its value must be an '
            "object mapping every listed category code to a number in [0, 1]. "
            "Include all codes exactly once. The probabilities must sum to 1."
        ),
    }
    scoped = request.model_copy(
        update={
            "categories": tuple(CategoryInput(code=k, name=v) for k, v in labels.items()),
            "processing_config": {
                **config,
                "model": {**config["model"], "llm_model": model.version},
                "pipeline": {**pipeline, "prompt_rules": rules, "prompt_contract": contract},
            },
        }
    )
    reply = client.classify(scoped)
    content = json.loads(reply.content) if isinstance(reply.content, str) else reply.content
    return content, reply.model, reply.usage


def infer(
    task: str,
    model: Model,
    client: LLMClient,
    request: ClassificationRequest,
    shortlist: list[str] | None = None,
) -> tuple[dict[str, Any], TokenUsage]:
    text = "\n".join(m.text for m in request.messages)
    language = "zh" if re.search(r"[\u3400-\u9fff]", (request.subject or "") + text) else "en"
    if language not in model.languages:
        raise ClassifierError("unsupported_language")
    usage = TokenUsage()
    version = model.version
    provider = model.provider
    if provider == "f94":
        result = fitted_prediction(
            task,
            version,
            subject=request.subject or "",
            thread_key=request.thread_key,
            registered=model.registered,
            posts=[
                {"opening": m.text, "attachments": list(m.attachments)} for m in request.messages
            ],
        )
        # The initial distribution is retained only by independent evaluations.
        result.pop("first_scores", None)
    else:
        labels = (
            dict(LICENSE_LABELS)
            if task == "license"
            else {c.code: f"{c.name} {c.description}".strip() for c in request.categories}
        )
        if shortlist:
            labels = {k: labels[k] for k in shortlist}
        if provider == "gliner":
            data = _local(
                "gliner",
                version,
                text=f"Subject: {request.subject or ''}\n\n{text}",
                labels={k: f"{model.prompt} {v}".strip() for k, v in labels.items()},
            )
        elif version == FakeLLM.model:
            if client.provider != FakeLLM.provider:
                raise ClassifierError("wrong_provider")
            provider = FakeLLM.provider
            data = {"scores": FakeLLM.distribution(request, labels, license_line=task == "license")}
        else:
            data, version, usage = _llm(model, client, request, labels)
        scores = Distribution.model_validate(data).scores
        if set(scores) != set(labels) or (
            model.provider == "llm" and not math.isclose(sum(scores.values()), 1, abs_tol=0.01)
        ):
            raise ClassifierError("invalid_distribution")
        code = ranked(scores)[0]
        result = {"scores": scores, "code": code}
        if task == "platform":
            result["fit"] = 1 - scores.get(OTHER, 0.0)
            if provider == FakeLLM.provider:
                result["is_marketing"] = bool(MARKETING.search(f"{request.subject or ''}\n{text}"))
    return {**result, "provider": provider, "model": version}, usage
