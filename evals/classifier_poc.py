"""Prepare, infer, and score the cloud LLM vs local GLiNER classifier PoC."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

from evals.poc_data import REVIEW_CODE, DataKind, Split, load_dataset, prepare_dataset, write_json
from evals.poc_models import (
    BASE_INSTRUCTIONS,
    InferenceError,
    LLMClassifier,
    LocalGLiNER,
    scores_for,
)
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.config import Settings
from app.learning.metrics import ScoredCase, score_cases
from app.models.category import UNCLASSIFIED_CODE
from app.pipeline.cleaning import DEFAULT_RULES_FILE


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    case_id: str
    expected: str
    scores: dict[str, float]
    served_by: str


class Predictions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dataset_version: str
    kind: DataKind
    split: Split
    catalog: list[str]
    run: dict
    cases: list[Prediction]


def auc_one_vs_rest(observations: list[tuple[float, bool]]) -> float | None:
    positives = sum(positive for _, positive in observations)
    negatives = len(observations) - positives
    if not positives or not negatives:
        return None
    wins = 0.0
    lower_negatives = 0
    for _, tied in groupby(sorted(observations), key=lambda observation: observation[0]):
        group = list(tied)
        positive_ties = sum(positive for _, positive in group)
        negative_ties = len(group) - positive_ties
        wins += positive_ties * (lower_negatives + negative_ties / 2)
        lower_negatives += negative_ties
    return wins / (positives * negatives)


def _validate_predictions(predictions: Predictions) -> dict[str, str]:
    catalog = tuple(predictions.catalog)
    if len(catalog) < 2 or len(catalog) != len(set(catalog)):
        raise ValueError("prediction catalog is missing categories or repeats codes")
    if REVIEW_CODE in catalog:
        raise ValueError("prediction catalog uses the reserved review code")
    expected = {case.case_id: case.expected for case in predictions.cases}
    if not expected or len(expected) != len(predictions.cases):
        raise ValueError("predictions must contain one result per case")
    if set(expected.values()) - set(catalog):
        raise ValueError("predictions include an expected label outside the catalog")
    for case in predictions.cases:
        scores_for(case.scores, catalog)
    return expected


def report_run(
    predictions: Predictions, thresholds: list[float], *, min_coverage: float
) -> dict[str, object]:
    _validate_predictions(predictions)
    if not thresholds or any(not 0 <= threshold <= 1 for threshold in thresholds):
        raise ValueError("thresholds must be in [0, 1]")
    if not 0 <= min_coverage <= 1:
        raise ValueError("minimum coverage must be in [0, 1]")
    if predictions.split == "holdout" and len(thresholds) != 1:
        raise ValueError("report one threshold selected before evaluating the holdout")
    catalog = predictions.catalog
    rows = [(case, max(catalog, key=case.scores.__getitem__)) for case in predictions.cases]
    scored = score_cases([ScoredCase(case.expected, label) for case, label in rows])
    matrix = {
        expected: {
            predicted: scored.confusion.get(expected, {}).get(predicted, 0) for predicted in catalog
        }
        for expected in catalog
    }
    counts = Counter(case.expected for case in predictions.cases)
    auc_by_class = {
        label: auc_one_vs_rest(
            [(case.scores[label], case.expected == label) for case in predictions.cases]
        )
        for label in catalog
    }
    defined = [value for value in auc_by_class.values() if value is not None]
    total = len(rows)
    threshold_results = []
    for threshold in sorted(set(thresholds)):
        decisions = {label: dict.fromkeys([*catalog, REVIEW_CODE], 0) for label in catalog}
        accepted = correct = 0
        for case, top in rows:
            if top == UNCLASSIFIED_CODE or case.scores[top] < threshold:
                decisions[case.expected][REVIEW_CODE] += 1
            else:
                decisions[case.expected][top] += 1
                accepted += 1
                correct += top == case.expected
        threshold_results.append(
            {
                "threshold": threshold,
                "review_rate": (total - accepted) / total,
                "coverage": accepted / total,
                "accepted_accuracy": correct / accepted if accepted else None,
                "confusion_with_review": decisions,
            }
        )
    eligible = [
        result
        for result in threshold_results
        if result["coverage"] >= min_coverage and result["accepted_accuracy"] is not None
    ]
    recommendation = None
    if predictions.kind == "confirmed" and predictions.split == "tuning" and eligible:
        recommendation = max(
            eligible,
            key=lambda x: (x["accepted_accuracy"], x["coverage"], -x["threshold"]),
        )["threshold"]
    return {
        "run": predictions.run,
        "served_by": sorted({case.served_by for case in predictions.cases}),
        "case_count": total,
        "support": {label: counts[label] for label in catalog},
        "confusion_matrix": matrix,
        "accuracy": sum(case.expected == label for case, label in rows) / total,
        "macro_f1": scored.macro_f1,
        "recall": scored.recall,
        "roc_auc_ovr": auc_by_class,
        "roc_auc_macro": sum(defined) / len(defined) if defined else None,
        "roc_auc_defined_class_count": len(defined),
        "thresholds": threshold_results,
        "min_coverage_for_recommendation": min_coverage,
        "recommended_threshold": recommendation,
    }


def _prepare(args: argparse.Namespace) -> dict[str, object]:
    dataset = prepare_dataset(
        args.manifest,
        kind=args.kind,
        catalog=args.catalog,
        source_root=args.source_root,
        cleaning=args.cleaning,
    )
    write_json(args.output, {"version": dataset.version, **dataset.model_dump(mode="json")})
    return {
        "dataset_version": dataset.version,
        "kind": dataset.kind,
        "case_counts": dict(Counter(case.split for case in dataset.cases)),
    }


def _infer(args: argparse.Namespace) -> dict[str, object]:
    dataset = load_dataset(args.dataset)
    cases = [case for case in dataset.cases if case.split == args.split]
    if not cases:
        raise ValueError(f"dataset has no {args.split} cases")
    if args.provider == "gliner":
        if not args.model:
            raise ValueError("--model is required for the local GLiNER checkpoint")
        if args.prompt is not None:
            raise ValueError("--prompt applies to the LLM; tune GLiNER descriptions via --catalog")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        model = LocalGLiNER(Path(args.model), dataset.categories)
    else:
        settings = Settings(_env_file=args.env_file) if args.env_file else Settings()
        instructions = (
            args.prompt.read_text(encoding="utf-8-sig") if args.prompt else BASE_INSTRUCTIONS
        )
        temperature = args.temperature if args.temperature is not None else settings.llm_temperature
        max_tokens = (
            args.max_tokens if args.max_tokens is not None else settings.llm_max_output_tokens
        )
        if not instructions.strip() or not 0 <= temperature <= 2 or max_tokens <= 0:
            raise ValueError("LLM prompt, temperature or output token limit is invalid")
        model = LLMClassifier(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
            model=args.model or settings.llm_model,
            categories=dataset.categories,
            instructions=instructions,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=settings.llm_timeout_seconds,
            region=settings.llm_region,
        )
    results = []
    try:
        for case in cases:
            try:
                scores, served_by = model.infer(case)
            except InferenceError as exc:
                raise ValueError(f"case {case.case_id[:12]}: {exc}") from None
            results.append(
                Prediction(
                    case_id=case.case_id, expected=case.category, scores=scores, served_by=served_by
                )
            )
        predictions = Predictions(
            dataset_version=dataset.version,
            kind=dataset.kind,
            split=args.split,
            catalog=[category.code for category in dataset.categories],
            run=dict(model.metadata),
            cases=results,
        )
        write_json(args.output, predictions.model_dump(mode="json"))
    finally:
        model.close()
    return {"dataset_version": dataset.version, "split": args.split, "case_count": len(results)}


def _report(args: argparse.Namespace) -> dict[str, object]:
    runs = [
        Predictions.model_validate_json(path.read_text(encoding="utf-8"))
        for path in args.predictions
    ]
    base = runs[0]
    expected = _validate_predictions(base)
    for run in runs[1:]:
        if (
            run.dataset_version != base.dataset_version
            or run.kind != base.kind
            or run.split != base.split
            or run.catalog != base.catalog
            or _validate_predictions(run) != expected
        ):
            raise ValueError("comparison requires the same frozen dataset, split and labels")
    if args.threshold and args.run_threshold:
        raise ValueError("choose shared --threshold or per-run --run-threshold")
    if args.run_threshold and len(args.run_threshold) != len(runs):
        raise ValueError("--run-threshold needs one value per predictions file")
    reports = [
        report_run(
            run,
            [args.run_threshold[index]] if args.run_threshold else args.threshold or [0.70],
            min_coverage=args.min_coverage,
        )
        for index, run in enumerate(runs)
    ]
    report = {"dataset_version": base.dataset_version, "kind": base.kind, "split": base.split}
    result = {**report, "reports": reports}
    if args.output:
        write_json(args.output, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="clean and freeze a labeled JSONL manifest")
    prepare.add_argument("--manifest", type=Path, required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--kind", choices=("exploratory", "confirmed", "synthetic"), required=True)
    prepare.add_argument("--source-root", type=Path)
    prepare.add_argument("--catalog", type=Path)
    prepare.add_argument("--cleaning", type=Path, default=DEFAULT_RULES_FILE)
    prepare.set_defaults(action=_prepare)

    infer = commands.add_parser("infer", help="save one score per class on one frozen split")
    infer.add_argument("--dataset", type=Path, required=True)
    infer.add_argument("--output", type=Path, required=True)
    infer.add_argument("--split", choices=("tuning", "holdout", "exploratory"), required=True)
    infer.add_argument("--provider", choices=("llm", "gliner"), required=True)
    infer.add_argument("--model", help="LLM model override or local GLiNER checkpoint path")
    infer.add_argument("--env-file", type=Path, help="LLM settings file override")
    infer.add_argument("--prompt", type=Path)
    infer.add_argument("--temperature", type=float)
    infer.add_argument("--max-tokens", type=int)
    infer.set_defaults(action=_infer)

    report = commands.add_parser("report", help="score cached predictions at chosen thresholds")
    report.add_argument("predictions", type=Path, nargs="+")
    report.add_argument("--threshold", type=float, action="append")
    report.add_argument("--run-threshold", type=float, action="append")
    report.add_argument("--min-coverage", type=float, default=0.80)
    report.add_argument("--output", type=Path)
    report.set_defaults(action=_report)

    args = parser.parse_args(argv)
    try:
        result = args.action(args)
    except (ValidationError, OSError, json.JSONDecodeError) as exc:
        print(f"{parser.prog}: {args.command}: {type(exc).__name__}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"{parser.prog}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
