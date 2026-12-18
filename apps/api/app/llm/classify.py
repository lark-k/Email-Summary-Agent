"""One classification: call the model, validate, and ask once more when the answer is invalid."""

from dataclasses import dataclass
from typing import Any

import structlog

from app.llm.base import ClassificationRequest, LLMClient, TokenUsage
from app.llm.output import ClassificationOutput, InvalidOutputError, parse_output
from app.models.enums import ReviewReason

logger = structlog.get_logger(__name__)

MAX_ATTEMPTS = 2


@dataclass(frozen=True)
class ClassificationResult:
    """The valid output, or None when every attempt was invalid and a person has to look."""

    output: ClassificationOutput | None
    model: str
    attempts: int
    usage: TokenUsage
    # What was wrong with the last invalid answer.
    errors: tuple[str, ...] = ()
    dropped_signals: tuple[str, ...] = ()
    # Business-category probabilities, highest first. Empty when the language model decided.
    category_scores: tuple[dict[str, Any], ...] = ()
    predictions: dict[str, Any] | None = None

    @property
    def needs_review(self) -> bool:
        return self.output is None

    @property
    def review_reasons(self) -> tuple[ReviewReason, ...]:
        return (ReviewReason.INVALID_OUTPUT,) if self.output is None else ()


def classify(
    client: LLMClient,
    request: ClassificationRequest,
    *,
    decided: tuple[str, float, bool] | None = None,
) -> ClassificationResult:
    """Classify a thread. `LLMError` from the client is passed on unchanged.

    `decided` is `(category, confidence, is_marketing)` from the category model. The
    language model then writes the summary for that category.
    """
    usage = TokenUsage()
    errors: tuple[str, ...] = ()
    model = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if decided is None:
            response = client.classify(request, errors=errors)
        else:
            response = client.classify(request, errors=errors, decision=decided[0])
        usage += response.usage
        model = response.model
        try:
            parsed = parse_output(
                response.content,
                has_attachments=request.has_attachments,
                allowed={category.code for category in request.categories},
                decided=decided,
            )
        except InvalidOutputError as exc:
            errors = exc.errors
            logger.warning(
                "llm_invalid_output",
                provider=client.provider,
                model=model,
                attempt=attempt,
                errors=list(errors),
            )
            continue
        if parsed.dropped_signals:
            logger.info(
                "llm_unknown_signals_dropped",
                provider=client.provider,
                model=model,
                count=len(parsed.dropped_signals),
            )
        return ClassificationResult(
            output=parsed.output,
            model=model,
            attempts=attempt,
            usage=usage,
            dropped_signals=parsed.dropped_signals,
        )
    return ClassificationResult(
        output=None, model=model, attempts=MAX_ATTEMPTS, usage=usage, errors=errors
    )
