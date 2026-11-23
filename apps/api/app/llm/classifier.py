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
    """One distribution over the categories that were offered. The values sum to 1."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    probabilities: dict[str, float]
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
        codes = [category.code for category in request.categories]
        subject = request.subject or ""
        text = "\n".join(message.text for message in request.messages)
        return CategoryProbabilities(
            probabilities=keyword_probabilities(subject, text, codes), model=self.model
        )


def keyword_probabilities(subject: str, text: str, codes: Sequence[str]) -> dict[str, float]:
    """The first matching keyword wins. The remainder is shared by the other categories."""
    offered = list(dict.fromkeys(codes))
    allowed = set(offered)
    for source, peak in ((subject, SUBJECT_CONFIDENCE), (text, TEXT_CONFIDENCE)):
        for code, pattern in CATEGORY_RULES:
            if code.value in allowed and pattern.search(source):
                return _peaked(offered, code.value, peak)
    if UNCLASSIFIED_CODE in allowed:
        return _peaked(offered, UNCLASSIFIED_CODE, UNMATCHED_CONFIDENCE)
    return _peaked(offered, offered[0], 1 / len(offered))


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
