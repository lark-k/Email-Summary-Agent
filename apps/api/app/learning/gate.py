"""Release gate for a candidate configuration against the active one.

The two runs must use the same example-set version, the same model parameters and the
same held-out cases. Classification metrics auto-pass only after every expected category
has enough cases. Fewer cases still show the numbers, but a person has to sign. An ad
false-kill increase or a parsing regression fails outright.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.learning.metrics import EvalReport

GateStatus = Literal["pass", "fail", "needs_signature", "not_comparable"]


@dataclass(frozen=True, slots=True)
class GatePolicy:
    min_cases_per_category: int = 20
    macro_f1_drop: float = 0.01
    recall_drop: float = 0.03

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any] | None) -> "GatePolicy":
        raw = dict((snapshot or {}).get("evaluation") or {})
        values: dict[str, Any] = {}
        if "min_cases_per_category" in raw:
            values["min_cases_per_category"] = int(raw["min_cases_per_category"])
        if "macro_f1_drop" in raw:
            values["macro_f1_drop"] = float(raw["macro_f1_drop"])
        if "recall_drop" in raw:
            values["recall_drop"] = float(raw["recall_drop"])
        return cls(**values)


@dataclass(frozen=True, slots=True)
class GateDecision:
    status: GateStatus
    reasons: tuple[str, ...]
    comparable: bool
    sufficient: bool

    @property
    def passed(self) -> bool:
        return self.status == "pass"


def judge_gate(
    baseline: EvalReport,
    candidate: EvalReport,
    *,
    case_counts: Mapping[str, int],
    policy: GatePolicy,
    same_example_set: bool,
    same_model: bool,
    same_held_out: bool,
    introduced: Sequence[str] = (),
) -> GateDecision:
    if not (same_example_set and same_model and same_held_out):
        reasons = []
        if not same_example_set:
            reasons.append("example_set_mismatch")
        if not same_model:
            reasons.append("model_mismatch")
        if not same_held_out:
            reasons.append("held_out_mismatch")
        return GateDecision("not_comparable", tuple(reasons), False, False)

    reasons: list[str] = []
    hard_fail = False
    if _rose(candidate.ad_false_kill_rate, baseline.ad_false_kill_rate):
        reasons.append("ad_false_kill_rose")
        hard_fail = True
    elif candidate.ad_false_kill_rate is None or baseline.ad_false_kill_rate is None:
        reasons.append("ad_false_kill_unknown")
    if candidate.parsing_pass_rate is None or baseline.parsing_pass_rate is None:
        reasons.append("parsing_unknown")
    elif (
        candidate.parsing_pass_rate < 1 or candidate.parsing_pass_rate < baseline.parsing_pass_rate
    ):
        reasons.append("parsing_regressed")
        hard_fail = True
    if hard_fail:
        return GateDecision("fail", tuple(reasons), True, _sufficient(case_counts, policy))

    expected = [label for label, count in case_counts.items() if count]
    sufficient = bool(expected) and all(
        case_counts[label] >= policy.min_cases_per_category for label in expected
    )
    if not sufficient or _thin(introduced, case_counts, policy):
        reasons.append("insufficient_cases")
        return GateDecision("needs_signature", tuple(reasons), True, False)
    if baseline.macro_f1 is None or candidate.macro_f1 is None:
        reasons.append("macro_f1_unknown")
        return GateDecision("needs_signature", tuple(reasons), True, True)
    if baseline.macro_f1 - candidate.macro_f1 > policy.macro_f1_drop:
        reasons.append("macro_f1_drop")
        hard_fail = True
    for label in expected:
        if case_counts[label] < policy.min_cases_per_category:
            continue
        drop = baseline.recall.get(label, 0.0) - candidate.recall.get(label, 0.0)
        if drop > policy.recall_drop:
            reasons.append(f"recall_drop:{label}")
            hard_fail = True
    if hard_fail:
        return GateDecision("fail", tuple(reasons), True, True)
    return GateDecision("pass", tuple(reasons), True, True)


def same_model(left: Mapping[str, Any], right: Mapping[str, Any], fields: Sequence[str]) -> bool:
    left_model = left.get("model") or {}
    right_model = right.get("model") or {}
    return all(left_model.get(name) == right_model.get(name) for name in fields)


def _sufficient(case_counts: Mapping[str, int], policy: GatePolicy) -> bool:
    expected = [label for label, count in case_counts.items() if count]
    return bool(expected) and all(
        case_counts[label] >= policy.min_cases_per_category for label in expected
    )


def _thin(introduced: Sequence[str], case_counts: Mapping[str, int], policy: GatePolicy) -> bool:
    """A category added by the candidate still needs its own held-out cases."""
    return any(case_counts.get(code, 0) < policy.min_cases_per_category for code in introduced)


def _rose(candidate: float | None, baseline: float | None) -> bool:
    return candidate is not None and baseline is not None and candidate > baseline + 1e-9
