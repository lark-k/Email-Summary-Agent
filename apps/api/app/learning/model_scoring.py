"""Score one fixed cohort, using the denominators of evals.classification.common.results."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.learning.datasets import Line
from app.learning.history_baselines import LICENSE, Matrix, license_metrics, per_class
from app.models import UNCLASSIFIED_CODE
from app.models.enums import CategoryCode

PLATFORM = tuple(code.value for code in CategoryCode)


@dataclass(frozen=True, slots=True)
class Decision:
    expected: str
    predicted: str
    automatic: bool
    first: str | None = None
    first_automatic: bool | None = None
    updates: int | None = None


def _matrix(labels: tuple[str, ...]) -> Matrix:
    return {code: dict.fromkeys(labels, 0) for code in labels}


def _platform(rows: Sequence[Decision], *, first: bool) -> dict:
    raw, accepted, full = (_matrix(PLATFORM) for _ in range(3))
    business = covered = automatic = correct = 0
    for row in rows:
        code = row.first if first else row.predicted
        auto = row.first_automatic if first else row.automatic
        if code is None or auto is None:
            raise ValueError("Missing first-contact prediction")
        raw[row.expected][code] += 1
        full[row.expected][code if auto else UNCLASSIFIED_CODE] += 1
        is_business = row.expected != UNCLASSIFIED_CODE
        business += is_business
        if auto:
            accepted[row.expected][code] += 1
            automatic += 1
            correct += row.expected == code
            covered += is_business
    return {
        "confusion": raw,
        "per_class": per_class(raw, PLATFORM),
        "automatic": automatic,
        "business_automatic": covered,
        "business_coverage": covered / max(business, 1),
        "correct": correct,
        "automatic_per_class": per_class(accepted, PLATFORM),
        "full_per_class": per_class(full, PLATFORM),
        "full_confusion": full,
    }


def score(line: Line, rows: Sequence[Decision]) -> dict:
    if not rows:
        raise ValueError("An empty evaluation has no score")
    if line == "license":
        matrix = _matrix(LICENSE)
        for row in rows:
            matrix[row.expected][row.predicted] += 1
        # Keep the negative class in the matrix and detail, out of macro F1.
        return {**license_metrics(matrix), "per_class": per_class(matrix, LICENSE)}
    return {
        "count": len(rows),
        "business": sum(row.expected != UNCLASSIFIED_CODE for row in rows),
        "updates": sum(row.updates or 0 for row in rows),
        "first": _platform(rows, first=True),
        "latest": _platform(rows, first=False),
    }
