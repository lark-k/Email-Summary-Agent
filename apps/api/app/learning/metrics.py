"""Classification and filter scores for one held-out evaluation."""

from collections import Counter, defaultdict
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScoredCase:
    expected: str
    predicted: str
    expected_marketing: bool = False
    predicted_marketing: bool = False


@dataclass(frozen=True, slots=True)
class EvalReport:
    macro_f1: float | None
    recall: dict[str, float]
    confusion: dict[str, dict[str, int]]
    ad_false_kill_rate: float | None
    parsing_pass_rate: float | None
    case_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            "macro_f1": self.macro_f1,
            "recall": self.recall,
            "confusion": self.confusion,
            "ad_false_kill_rate": self.ad_false_kill_rate,
            "parsing_pass_rate": self.parsing_pass_rate,
            "case_count": self.case_count,
        }


def score_cases(
    cases: list[ScoredCase], *, parsing_passed: int | None = None, parsing_total: int | None = None
) -> EvalReport:
    labels = sorted({case.expected for case in cases} | {case.predicted for case in cases})
    confusion: dict[str, dict[str, int]] = {label: dict.fromkeys(labels, 0) for label in labels}
    expected_count: Counter[str] = Counter()
    predicted_count: Counter[str] = Counter()
    for case in cases:
        confusion.setdefault(case.expected, defaultdict(int))
        confusion[case.expected][case.predicted] = (
            confusion[case.expected].get(case.predicted, 0) + 1
        )
        expected_count[case.expected] += 1
        predicted_count[case.predicted] += 1
    recall = {
        label: _ratio(confusion.get(label, {}).get(label, 0), expected_count[label])
        for label in labels
        if expected_count[label]
    }
    f1_scores = [_f1(label, confusion, expected_count, predicted_count) for label in labels]
    genuine = [case for case in cases if not case.expected_marketing]
    killed = sum(case.predicted_marketing for case in genuine)
    parsing = None
    if parsing_total:
        parsing = _ratio(parsing_passed or 0, parsing_total)
    return EvalReport(
        macro_f1=round(sum(f1_scores) / len(f1_scores), 4) if f1_scores else None,
        recall={label: round(value, 4) for label, value in recall.items()},
        confusion={label: dict(row) for label, row in confusion.items()},
        ad_false_kill_rate=round(killed / len(genuine), 4) if genuine else None,
        parsing_pass_rate=None if parsing is None else round(parsing, 4),
        case_count=len(cases),
    )


def _f1(
    label: str,
    confusion: dict[str, dict[str, int]],
    expected_count: Counter[str],
    predicted_count: Counter[str],
) -> float:
    tp = confusion.get(label, {}).get(label, 0)
    return _harmonic(_ratio(tp, predicted_count[label]), _ratio(tp, expected_count[label]))


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _harmonic(precision: float, recall: float) -> float:
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0
