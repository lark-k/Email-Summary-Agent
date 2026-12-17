"""Freeze conversation-isolated F94 data, tune on out-of-fold scores and audit dispatch."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from evals.classifier_poc import Prediction, Predictions, _validate_predictions, auc_one_vs_rest
from evals.poc_data import Case, Dataset, fingerprint, load_dataset, write_json

from app.llm.base import CategoryInput

CODES = ("activation", "reset", "trial", "renew", "unclassified")
DISPATCH = CODES[:-1]
UNCLASSIFIED = CODES[-1]
SEED = 9406
SPLIT_VERSION = "f94-group-stratified-v1"
LINEAR_MODELS = ("linear-word", "linear-word-char")
DEFAULT_OUTPUT = Path("evals/samples/demo/mail/poc-review/f94-20261206")
DEFAULT_SOURCE = Path("evals/samples/demo/mail/email-group")
DESCRIPTIONS = (
    "Help activating or registering an existing license or serial number.",
    "Reset an existing activation or release a device for a license transfer.",
    "Request a new temporary evaluation license or a free trial.",
    "Extend an existing license, including procurement for its next term.",
    "Other customer requests outside these four license actions.",
)


def _stratified_holdout(rows):
    """Choose intact, unexposed clusters, targeting per-class counts and group mix."""
    groups = defaultdict(list)
    for row in rows:
        groups[row.cluster_id].append(row)
    total = Counter(row.category for row in rows)
    by_source = Counter((row.category, row.group) for row in rows)
    targets = {label: min(n // 2, max(20, round(n / 5))) for label, n in total.items()}
    targets_source = {key: n * targets[key[0]] / total[key[0]] for key, n in by_source.items()}
    available = {}
    for key, members in groups.items():
        if any(r.prior_exposure for r in members):
            continue
        counts = Counter(r.category for r in members)
        source_counts = Counter((r.category, r.group) for r in members)
        available[key] = counts, source_counts, fingerprint([SEED, key])
    achieved = Counter()
    achieved_source = Counter()
    chosen = set()

    def gain(current, desired, step):
        # Squared-error improvement, scaled to avoid a large class drowning out rare ones.
        return sum(
            (2 * (desired[k] - current[k]) * n - n * n) / max(1, desired[k])
            for k, n in step.items()
        )

    while available:
        best = None
        best_rank = (0.0, 0.0, "")
        for key, (counts, src, tie) in available.items():
            if any(achieved[k] + n >= total[k] for k, n in counts.items()):
                continue
            improvement = gain(achieved, targets, counts)
            # Meet the class target first, preserve the two mailboxes' mix among ties.
            if improvement <= 0:
                continue
            rank = (improvement, gain(achieved_source, targets_source, src), tie)
            if best is None or rank > best_rank:
                best, best_rank = key, rank
        if best is None:
            break
        counts, source_counts, _ = available.pop(best)
        chosen.add(best)
        achieved.update(counts)
        achieved_source.update(source_counts)
    return chosen


def freeze(source: Path, output: Path):
    from evals.f94_annotations import ANNOTATION_VERSION, load_annotations
    from sklearn.model_selection import StratifiedGroupKFold

    rows, audit = load_annotations(source)
    rows = sorted(rows, key=lambda r: r.case_id)
    if len({r.case_id for r in rows}) != len(rows) or {r.category for r in rows} != set(CODES):
        raise ValueError("annotations must have unique case IDs and all five categories")
    held = _stratified_holdout(rows)
    tuning = [r for r in rows if r.cluster_id not in held]
    labels = [r.category for r in tuning]
    clusters = [r.cluster_id for r in tuning]
    folds = {}
    cv = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED)
    for fold, (fit_idx, val_idx) in enumerate(cv.split(tuning, labels, clusters)):
        if {labels[i] for i in fit_idx} != set(CODES):
            raise ValueError("training fold has insufficient class support")
        folds.update({tuning[i].case_id: fold for i in val_idx})
    data = Dataset(
        kind="confirmed",
        categories=tuple(
            CategoryInput(code=k, name=k.capitalize(), description=d)
            for k, d in zip(CODES, DESCRIPTIONS, strict=True)
        ),
        cases=tuple(
            Case(
                case_id=r.case_id,
                thread_id=r.case_id,
                category=r.category,
                text=r.text,
                subject=r.subject,
                split="holdout" if r.cluster_id in held else "tuning",
            )
            for r in rows
        ),
        cleaning_hash=audit["cleaning_hash"],
        redaction_version=ANNOTATION_VERSION,
        split_version=SPLIT_VERSION,
    )
    version = data.version
    splits = {
        "dataset_version": version,
        "input_version": audit["input_version"],
        "seed": SEED,
        "clusters": {r.case_id: r.cluster_id for r in rows},
        "folds": folds,
        "prior_exposure": [r.case_id for r in rows if r.prior_exposure],
        "mailboxes": {r.case_id: r.group for r in rows},
        "stats": {
            name: dict(Counter(c.category for c in data.cases if c.split == name))
            for name in ("holdout", "tuning")
        },
    }
    splits["isolation"] = check_isolation(data, splits)
    write_json(output / "annotations-audit.json", audit)
    write_json(output / "split.json", splits)
    write_json(output / "dataset.json", {"version": version, **data.model_dump(mode="json")})
    return splits["stats"]


def check_isolation(data, manifest):
    """Validate saved membership before reusing folds or accepting a frozen dataset."""
    if manifest["dataset_version"] != data.version:
        raise ValueError("folds do not match frozen dataset")
    train = {c.case_id for c in data.cases if c.split == "tuning"}
    test = {c.case_id for c in data.cases if c.split == "holdout"}
    clusters, folds = manifest["clusters"], manifest["folds"]
    if (
        not test
        or set(clusters) != train | test
        or set(folds) != train
        or set(folds.values()) != set(range(5))
    ):
        raise ValueError("split membership is incomplete")
    if not set(manifest["prior_exposure"]).issubset(train):
        raise ValueError("historically exposed case in holdout or outside frozen dataset")
    cluster_partition = {}
    for case_id, cluster in clusters.items():
        partition = folds.get(case_id, "holdout")
        if cluster_partition.setdefault(cluster, partition) != partition:
            raise ValueError("duplicate cluster crosses a fold or the holdout boundary")
    return {
        "holdout_cluster_count": len({clusters[k] for k in test}),
        "holdout_clusters_per_class": {
            label: len(
                {
                    clusters[c.case_id]
                    for c in data.cases
                    if c.case_id in test and c.category == label
                }
            )
            for label in CODES
        },
        "historically_exposed_in_holdout": 0,
        "overlapping_clusters": 0,
    }


def _ratio(n, d):
    return n / d if d else None


def _fhalf(tp, fp, fn):
    return _ratio(5 * tp, 5 * tp + 4 * fp + fn)


def _top(case, catalog):
    return max(catalog, key=case.scores.__getitem__)


def metrics(predictions, thresholds):
    """Low-confidence and unclassified cases both go to review (five-way output)."""
    matrix = {label: dict.fromkeys(CODES, 0) for label in CODES}
    rejected = Counter()
    raw_unclassified = 0
    for case in predictions.cases:
        label = _top(case, predictions.catalog)
        if label == UNCLASSIFIED:
            raw_unclassified += 1
        elif thresholds[label] is None or case.scores[label] < thresholds[label]:
            rejected[case.expected] += 1
            label = UNCLASSIFIED
        matrix[case.expected][label] += 1
    support = {k: sum(row.values()) for k, row in matrix.items()}
    predicted = {k: sum(row[k] for row in matrix.values()) for k in CODES}
    tp = {k: matrix[k][k] for k in CODES}
    total = len(predictions.cases)
    accepted = sum(predicted[k] for k in DISPATCH)
    correct = sum(tp[k] for k in DISPATCH)
    fhalf = {k: _fhalf(tp[k], predicted[k] - tp[k], support[k] - tp[k]) for k in CODES}
    recall = {k: _ratio(tp[k], support[k]) for k in CODES}
    return {
        "confusion_matrix": matrix,
        "support": support,
        "predicted_count": predicted,
        "accuracy": sum(tp.values()) / total,
        "coverage": accepted / total,
        "accepted_accuracy": _ratio(correct, accepted),
        "review_count": total - accepted,
        "unclassified_rate": predicted[UNCLASSIFIED] / total,
        "raw_unclassified_count": raw_unclassified,
        "rejected_by_expected": dict(rejected),
        "precision": {k: _ratio(tp[k], predicted[k]) for k in CODES},
        "recall": recall,
        "f0.5": fhalf,
        "dispatch_macro_f0.5": sum(fhalf[k] or 0 for k in DISPATCH) / len(DISPATCH),
        "dispatch_macro_recall": sum(recall[k] or 0 for k in DISPATCH) / len(DISPATCH),
        "correct_dispatches": correct,
        "incorrect_dispatches": accepted - correct,
        "license_recall": _ratio(correct, sum(support[k] for k in DISPATCH)),
    }


def _validate(predictions):
    _validate_predictions(predictions)
    if tuple(predictions.catalog) != CODES or predictions.kind != "confirmed":
        raise ValueError("expected the F94 confirmed five-class catalog")


def _report(predictions, thresholds):
    return {
        "dataset_version": predictions.dataset_version,
        "run": predictions.run,
        "split": predictions.split,
        "thresholds": thresholds,
        "raw": metrics(predictions, dict.fromkeys(DISPATCH, 0.0)),
        "uniform": metrics(predictions, dict.fromkeys(DISPATCH, 0.7)),
        "routed": metrics(predictions, thresholds),
        "roc_auc": {
            k: auc_one_vs_rest([(c.scores[k], c.expected == k) for c in predictions.cases])
            for k in CODES
        },
    }


def tune(predictions: Predictions, objective="f0.5"):
    _validate(predictions)
    if predictions.split != "tuning":
        raise ValueError("threshold selection requires tuning scores")
    if objective not in {"accuracy", "f0.5"}:
        raise ValueError("unknown threshold objective")
    thresholds = {}
    scans = {}
    for label in DISPATCH:
        members = [c for c in predictions.cases if _top(c, predictions.catalog) == label]
        support = sum(c.expected == label for c in predictions.cases)
        raw_tp = sum(c.expected == label for c in members)
        scan = []
        for i in range(101):
            threshold = i / 100
            passed = [c for c in members if c.scores[label] >= threshold]
            tp = sum(c.expected == label for c in passed)
            fp = len(passed) - tp
            # Rejected cases become unclassified. A rejected wrong License subtype
            # stays wrong, whereas a rejected true unclassified becomes correct.
            correct_after = tp + sum(
                c.expected == UNCLASSIFIED and c.scores[label] < threshold for c in members
            )
            scan.append(
                {
                    "threshold": threshold,
                    "tp": tp,
                    "correct_after": correct_after,
                    "fp": fp,
                    "fn": support - tp,
                    "precision": _ratio(tp, len(passed)),
                    "recall": _ratio(tp, support),
                    "f0.5": _fhalf(tp, fp, support - tp),
                    "coverage": len(passed) / len(predictions.cases),
                }
            )
        if raw_tp:
            eligible = [r for r in scan if r["tp"] >= math.ceil(0.75 * raw_tp)]
            criterion = "correct_after" if objective == "accuracy" else "f0.5"
            best = max(eligible, key=lambda r: (r[criterion], r["tp"], -r["threshold"]))
            thresholds[label] = best["threshold"]
        else:
            # No verified correct dispatches: defer this category, including scores of 1.
            # Use null rather than an invalid numeric threshold greater than 1.
            thresholds[label] = None
        scans[label] = scan
    return {**_report(predictions, thresholds), "objective": objective, "scan": scans}


def verify_frozen(predictions, frozen):
    _validate(predictions)
    if predictions.split != "holdout" or frozen["split"] != "tuning":
        raise ValueError("holdout requires a report frozen on tuning scores")
    if predictions.dataset_version != frozen["dataset_version"] or predictions.run != frozen["run"]:
        raise ValueError("frozen model configuration or dataset version mismatch")
    thresholds = frozen["thresholds"]
    if set(thresholds) != set(DISPATCH) or any(
        t is not None and not (type(t) in (int, float) and 0 <= t <= 1) for t in thresholds.values()
    ):
        raise ValueError("invalid frozen thresholds")
    return {**_report(predictions, thresholds), "objective": frozen.get("objective", "f0.5")}


def _linear_model(name):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, make_pipeline

    words = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, max_features=65000)
    features = words
    if name == "linear-word-char":
        chars = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True, max_features=65000
        )
        features = FeatureUnion([("word", words), ("character", chars)])
    return make_pipeline(features, LogisticRegression(C=4, class_weight="balanced", max_iter=500))


def score_linear(output: Path, name: str, split: str):
    from importlib.metadata import version

    from threadpoolctl import threadpool_limits

    data = load_dataset(output / "dataset.json")
    folds = json.loads((output / "split.json").read_text(encoding="utf-8"))
    check_isolation(data, folds)
    train = [c for c in data.cases if c.split == "tuning"]
    fold_ids = folds["folds"]
    variants = sorted(set(fold_ids.values())) if split == "tuning" else [None]
    predictions = []

    def inputs(rows):
        return [f"{c.subject}\n{c.subject}\n{c.text}" for c in rows]

    for fold in variants:
        fit = [c for c in train if fold_ids[c.case_id] != fold]
        test = (
            [c for c in train if fold_ids[c.case_id] == fold]
            if fold is not None
            else [c for c in data.cases if c.split == "holdout"]
        )
        with threadpool_limits(limits=1):
            model = _linear_model(name).fit(inputs(fit), [c.category for c in fit])
            scores = model.predict_proba(inputs(test))
        for case, values in zip(test, scores, strict=True):
            predictions.append(
                Prediction(
                    case_id=case.case_id,
                    expected=case.category,
                    scores=dict(zip(model.classes_, values, strict=True)),
                    served_by=name,
                )
            )
    return Predictions(
        dataset_version=data.version,
        kind=data.kind,
        split=split,
        catalog=list(CODES),
        cases=sorted(predictions, key=lambda p: p.case_id),
        run={
            "model": name,
            "version": 1,
            "sklearn": version("scikit-learn"),
            "folds_sha256": fingerprint(fold_ids),
            "regularization_C": 4,
            "class_weight": "balanced",
            "text": "subject twice plus cleaned first post",
        },
    )


def check_alignment(data, predictions):
    expected = {c.case_id: c.category for c in data.cases if c.split == predictions.split}
    if (
        predictions.dataset_version != data.version
        or _validate_predictions(predictions) != expected
    ):
        raise ValueError("scores do not match every case and label in the frozen split")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    prepare = subs.add_parser("freeze")
    prepare.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    prepare.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    linear = subs.add_parser("linear")
    linear.add_argument("--model", choices=LINEAR_MODELS, required=True)
    linear.add_argument("--split", choices=("tuning", "holdout"), required=True)
    linear.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    for cmd in ("tune", "validate"):
        p = subs.add_parser(cmd)
        p.add_argument("--scores", type=Path, required=True)
        p.add_argument("--output", type=Path, required=True)
        p.add_argument("--dataset", type=Path, default=DEFAULT_OUTPUT / "dataset.json")
        if cmd == "validate":
            p.add_argument("--frozen", type=Path, required=True)
        else:
            p.add_argument("--objective", choices=("f0.5", "accuracy"), default="f0.5")
    args = parser.parse_args()
    if args.cmd == "freeze":
        print(json.dumps(freeze(args.source, args.output_dir)))
        return
    if args.cmd == "linear":
        output = args.output_dir
        base = output / f"{args.model}-tuning-report.json"
        if args.split == "holdout" and not base.exists():
            parser.error("freeze tuning report before scoring holdout")
        predictions = score_linear(output, args.model, args.split)
        check_alignment(load_dataset(output / "dataset.json"), predictions)
        if args.split == "tuning":
            report = tune(predictions)
        else:
            report = verify_frozen(predictions, json.loads(base.read_text(encoding="utf-8")))
        prefix = f"{args.model}-{args.split}"
        write_json(output / f"{prefix}-scores.json", predictions.model_dump(mode="json"))
        write_json(output / f"{prefix}-report.json", report)
    else:
        predictions = Predictions.model_validate_json(args.scores.read_text(encoding="utf-8"))
        check_alignment(load_dataset(args.dataset), predictions)
        if args.cmd == "tune":
            report = tune(predictions, args.objective)
        else:
            report = verify_frozen(predictions, json.loads(args.frozen.read_text(encoding="utf-8")))
        write_json(args.output, report)
    print(json.dumps({"thresholds": report["thresholds"], "routed": report["routed"]}))


if __name__ == "__main__":
    main()
