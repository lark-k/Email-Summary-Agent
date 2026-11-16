"""Score a held-out fixture and print the evaluation report.

The fixture is synthetic on purpose: it checks the metric definitions, not a live model.
Real held-out cases are frozen in `eval_case` when an annotation is confirmed for evaluation.

Usage, from apps/api: python ../../evals/run_eval.py [FIXTURE]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.learning.metrics import ScoredCase, score_cases

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "held_out.json"


def load_report(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = [
        ScoredCase(
            expected=item["expected"],
            predicted=item["predicted"],
            expected_marketing=bool(item.get("expected_marketing", False)),
            predicted_marketing=bool(item.get("predicted_marketing", False)),
        )
        for item in data["cases"]
    ]
    parsing = data.get("parsing") or {}
    return score_cases(
        cases,
        parsing_passed=parsing.get("passed"),
        parsing_total=parsing.get("total"),
    ).as_dict()


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    print(json.dumps(load_report(path), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
