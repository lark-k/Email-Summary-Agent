"""Category probabilities before the summary model runs.

`fake` answers from the same keywords as `FakeLLM` and never leaves the machine.
`jev` is the TypeSafe client in `app.llm.jev`. A failed call is not a category:
the pipeline leaves the thread for the next run and does not ask the language
model to fill one in.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from app.llm.base import ClassificationRequest, TokenUsage
from app.llm.fake import (
    CATEGORY_RULES,
    MARKETING,
    SUBJECT_CONFIDENCE,
    TEXT_CONFIDENCE,
    UNMATCHED_CONFIDENCE,
)
from app.models.category import UNCLASSIFIED_CODE


class ClassifierError(Exception):
    """The classifier could not be reached, refused the call, or returned no distribution.

    The message is a short code. It never quotes the request or the response body.
    """


class CategoryProbabilities(BaseModel):
    """One distribution over the business categories, plus the two yes-or-no answers.

    `probabilities` sums to 1 and does not include `unclassified`. `fits` is how likely
    the thread belongs to one of those categories. `is_marketing` is the marketing
    yes-or-no, already compared with 0.70.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    probabilities: dict[str, float]
    fits: float
    is_marketing: bool
    model: str
    usage: TokenUsage = TokenUsage()


class Classifier(ABC):
    """A category model. It does not write the summary."""

    provider: ClassVar[str]

    @abstractmethod
    def distribute(self, request: ClassificationRequest) -> CategoryProbabilities:
        """Probabilities for this thread. `ClassifierError` leaves the thread unwritten."""

    def close(self) -> None:  # noqa: B027
        """Release network connections; the fake classifier has none."""


class FakeClassifier(Classifier):
    """Keyword probabilities for local runs and tests. Same mail, same distribution."""

    provider = "fake"
    model = "fake-keywords"

    def distribute(self, request: ClassificationRequest) -> CategoryProbabilities:
        codes = [
            category.code for category in request.categories if category.code != UNCLASSIFIED_CODE
        ]
        if not codes:
            raise ClassifierError("invalid_response")
        subject = request.subject or ""
        text = "\n".join(message.text for message in request.messages)
        winner, peak = _keyword(subject, text, codes)
        if winner is None:
            probabilities = _peaked(codes, codes[0], 1 / len(codes))
            fits = UNMATCHED_CONFIDENCE
        else:
            probabilities = _peaked(codes, winner, peak)
            fits = peak
        return CategoryProbabilities(
            probabilities=probabilities,
            fits=fits,
            is_marketing=bool(MARKETING.search(f"{subject}\n{text}")),
            model=self.model,
        )


def _keyword(
    subject: str, text: str, codes: Sequence[str]
) -> tuple[str, float] | tuple[None, None]:
    """The first matching business category and the fixed peak, or neither."""
    allowed = set(codes)
    for source, peak in ((subject, SUBJECT_CONFIDENCE), (text, TEXT_CONFIDENCE)):
        for code, pattern in CATEGORY_RULES:
            if code.value in allowed and pattern.search(source):
                return code.value, peak
    return None, None


def _peaked(codes: list[str], winner: str, peak: float) -> dict[str, float]:
    others = [code for code in codes if code != winner]
    if not others:
        return {winner: 1.0}
    top = min(max(peak, 0.0), 1.0)
    share = (1.0 - top) / len(others)
    probabilities = {code: share for code in others}
    probabilities[winner] = top
    # Float division can leave a remainder; the last other category absorbs it.
    probabilities[others[-1]] += 1.0 - sum(probabilities.values())
    return probabilities
