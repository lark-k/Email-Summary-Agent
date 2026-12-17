from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def experiment(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    return import_module("evals.f94_thresholds")


def predictions(module, cases, split="tuning"):
    return module.Predictions(
        dataset_version="version",
        split=split,
        kind="confirmed",
        catalog=list(module.CODES),
        run={"model": "fixture"},
        cases=[
            module.Prediction(
                case_id=str(i),
                expected=expected,
                served_by="fixture",
                scores={code: confidence if code == top else 0.1 for code in module.CODES},
            )
            for i, (expected, top, confidence) in enumerate(cases)
        ],
    )


def test_frozen_cutoffs_distinguish_correct_dispatch_review_and_outside_scope(experiment):
    rows = [
        ("trial", "trial", 0.81),
        ("trial", "trial", 0.75),
        ("unclassified", "trial", 0.65),
        ("reset", "unclassified", 0.99),
        ("unclassified", "activation", 1.0),
    ]
    tuned = experiment.tune(predictions(experiment, rows))
    assert tuned["thresholds"]["trial"] == 0.66
    assert tuned["thresholds"]["activation"] is None
    assert tuned["routed"]["review_count"] == 3
    assert tuned["routed"]["accuracy"] == 4 / 5
    assert tuned["routed"]["accepted_accuracy"] == 1
    assert tuned["routed"]["recall"]["reset"] == 0
    assert tuned["routed"]["raw_unclassified_count"] == 1
    assert tuned["routed"]["rejected_by_expected"] == {"unclassified": 2}
    held = predictions(experiment, [("trial", "trial", 0.66)], split="holdout")
    assert experiment.verify_frozen(held, tuned)["routed"]["correct_dispatches"] == 1
    with pytest.raises(ValueError, match="requires tuning"):
        experiment.tune(held)
    with pytest.raises(ValueError, match="mismatch"):
        experiment.verify_frozen(held.model_copy(update={"run": {"model": "other"}}), tuned)


def test_holdout_groups_survive_mixed_labels_and_prior_exposure(experiment):
    def row(group, category, exposed=False):
        return SimpleNamespace(
            cluster_id=group, category=category, group="source", prior_exposure=exposed
        )

    rows = [row(i, category) for i in range(18) for category in ("trial", "reset")]
    rows.extend((row(119, "trial", True), row(119, "reset")))
    chosen = experiment._stratified_holdout(rows)
    assert 119 not in chosen
    assert len(chosen) == 9
    assert experiment._stratified_holdout(list(reversed(rows))) == chosen


def test_accuracy_objective_counts_wrong_license_subtypes_as_errors_after_rejection(experiment):
    rows = [("trial", "trial", s) for s in (0.95, 0.9, 0.89, 0.45)]
    rows += [("reset", "trial", 0.60), ("renew", "trial", 0.55), ("unclassified", "trial", 0.35)]
    scores = predictions(experiment, rows)
    selected = experiment.tune(scores, objective="accuracy")
    assert selected["thresholds"]["trial"] == 0.36
    assert selected["routed"]["accuracy"] == 5 / 7
    assert experiment.tune(scores)["routed"]["accuracy"] == 4 / 7


def test_split_audit_rejects_holdout_and_fold_leakage(experiment):
    cases = [
        SimpleNamespace(case_id=str(i), category="trial", split="tuning" if i < 5 else "holdout")
        for i in range(6)
    ]
    data = SimpleNamespace(cases=cases, version="frozen")
    manifest = {
        "dataset_version": "frozen",
        "clusters": {str(i): str(i) for i in range(6)},
        "folds": {str(i): i for i in range(5)},
        "prior_exposure": ["0"],
    }
    assert experiment.check_isolation(data, manifest)["holdout_cluster_count"] == 1
    for index in ("1", "5"):
        bad_clusters = {**manifest["clusters"], index: "0"}
        with pytest.raises(ValueError, match="crosses"):
            experiment.check_isolation(data, {**manifest, "clusters": bad_clusters})
    with pytest.raises(ValueError, match="historically"):
        experiment.check_isolation(data, {**manifest, "prior_exposure": ["5"]})


def test_threshold_search_retains_at_least_three_quarters_of_raw_hits(experiment):
    rows = [("renew", "renew", score) for score in (0.95, 0.94, 0.70, 0.50)]
    rows += [("unclassified", "renew", 0.80)] * 5
    rows += [("unclassified", "renew", 0.60)] * 8
    report = experiment.tune(predictions(experiment, rows))
    assert report["thresholds"]["renew"] == 0.61
    assert report["routed"]["recall"]["renew"] == 0.75
    unconstrained = max(report["scan"]["renew"], key=lambda row: row["f0.5"])
    assert unconstrained["tp"] == 2
