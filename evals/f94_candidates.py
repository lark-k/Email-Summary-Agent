"""Score a frozen F94 split with two English GLiNER label catalogs, entirely offline."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from evals.classifier_poc import Prediction, Predictions
from evals.poc_data import Dataset, fingerprint, load_dataset, write_json
from evals.poc_models import LocalGLiNER, scores_for

from app.llm.base import CategoryInput

NAMES = {
    "activation": "Activation failure",
    "reset": "Reset",
    "trial": "Free trial",
    "renew": "Existing license renewal",
    "unclassified": "Other request",
}
DESCRIPTIONS = {
    "activation": (
        "The customer is trying to activate or register an existing license key and gets "
        "an error. The requested action is to diagnose or complete activation."
    ),
    "reset": (
        "The customer asks to reset or release an existing activation, device binding, "
        "serial registration or account access, for example after replacing a computer."
    ),
    "trial": (
        "The customer asks for a new free trial key or temporary evaluation entitlement "
        "to test the software."
    ),
    "renew": (
        "The customer asks to renew or extend an existing software entitlement for another "
        "term. An expiry question by itself does not request a renewal."
    ),
    "unclassified": (
        "Product support, bug reports, usage questions, feature requests, information "
        "about licenses, new purchases, paperwork, product demos or acknowledgements."
    ),
}
# GLiNER's regex word splitter runs on the combined subject/body before subword encoding.
# A continuous span of Chinese letters can therefore count as one item.
WORD_CAP = 160


def catalog(variant: str) -> tuple[CategoryInput, ...]:
    if variant not in ("short", "contrast"):
        raise ValueError("unknown F94 GLiNER catalog")
    return tuple(
        CategoryInput(
            code=code, name=name, description=DESCRIPTIONS[code] if variant == "contrast" else ""
        )
        for code, name in NAMES.items()
    )


def score(dataset: Dataset, model: Path, variant: str, split: str, batch_size: int) -> Predictions:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    categories = catalog(variant)
    codes = [category.code for category in dataset.categories]
    if set(codes) != set(NAMES):
        raise ValueError("dataset must use the F94 five-class label space")
    cases = [case for case in dataset.cases if case.split == split]
    if not cases or batch_size < 1:
        raise ValueError("the split must contain cases and batch size must be positive")
    gliner = LocalGLiNER(model, categories)
    predictions = []
    for start in range(0, len(cases), batch_size):
        batch = cases[start : start + batch_size]
        texts = [f"Subject: {case.subject}\n\n{case.text}" for case in batch]
        results = gliner.extractor.batch_extract(
            texts, gliner.schema, batch_size=batch_size, include_confidence=True, max_len=WORD_CAP
        )
        for case, result in zip(batch, results, strict=True):
            labels = result[gliner.TASK]
            if len(labels) != len(codes):
                raise ValueError("GLiNER returned an unexpected number of scores")
            scores = scores_for({v["label"]: v["confidence"] for v in labels}, tuple(codes))
            predictions.append(
                Prediction(
                    case_id=case.case_id,
                    expected=case.category,
                    served_by=gliner.name,
                    scores=scores,
                )
            )
        if len(predictions) // 250 > start // 250:
            print(f"{variant}: scored {len(predictions)}/{len(cases)}", flush=True)
    prompt = [c.model_dump() for c in categories]
    return Predictions(
        dataset_version=dataset.version,
        split=split,
        kind=dataset.kind,
        catalog=codes,
        run={
            **gliner.metadata,
            "variant": variant,
            "prompt_sha256": fingerprint(prompt),
            "categories": prompt,
            "max_words": WORD_CAP,
            "batch_size": batch_size,
        },
        cases=predictions,
    )


def score_readout(dataset_path: Path, split: str) -> Predictions:
    """Fit a supervised head on the ten frozen zero-shot scores using intact folds."""
    from importlib.metadata import version

    import numpy as np
    from evals.f94_thresholds import check_alignment
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    root = dataset_path.parent
    dataset = load_dataset(dataset_path)
    catalog_codes = [category.code for category in dataset.categories]
    fold_info = json.loads((root / "split.json").read_text(encoding="utf-8"))
    folds = fold_info["folds"]
    tuning = [case for case in dataset.cases if case.split == "tuning"]
    if fold_info["dataset_version"] != dataset.version or set(folds) != {c.case_id for c in tuning}:
        raise ValueError("folds must match every tuning case")
    if split not in {"tuning", "holdout"}:
        raise ValueError("the GLiNER readout requires a frozen tuning/holdout split")
    cases = tuning if split == "tuning" else tuning + [c for c in dataset.cases if c.split == split]
    columns = []
    inputs = {}
    for variant in ("short", "contrast"):
        scores = {}
        for part in dict.fromkeys(c.split for c in cases):
            path = root / f"gliner-{variant}-{part}-scores.json"
            base = Predictions.model_validate_json(path.read_text(encoding="utf-8"))
            if base.split != part or base.run.get("variant") != variant:
                raise ValueError("GLiNER input split or variant mismatch")
            check_alignment(dataset, base)
            if part == "tuning":
                inputs[variant] = base.run
            elif inputs[variant] != base.run:
                raise ValueError("GLiNER base model metadata changed after tuning")
            scores.update({c.case_id: c.scores for c in base.cases})
        columns.append([[scores[c.case_id][k] for k in catalog_codes] for c in cases])
    probabilities = np.clip(np.hstack(columns), 1e-6, 1 - 1e-6)
    x = np.log(probabilities / (1 - probabilities))
    y = np.array([c.category for c in tuning])
    groups = np.array([folds[c.case_id] for c in tuning])
    splits = (
        [(np.where(groups != f)[0], np.where(groups == f)[0]) for f in sorted(set(groups))]
        if split == "tuning"
        else [(np.arange(len(tuning)), np.arange(len(tuning), len(cases)))]
    )
    rows = []
    for train, test in splits:
        model = make_pipeline(
            StandardScaler(), LogisticRegression(C=0.5, class_weight="balanced", max_iter=1000)
        )
        model.fit(x[train], y[train])
        if set(model.classes_) != set(catalog_codes):
            raise ValueError("training fold lacks one of the five classes")
        for index, row in zip(test, model.predict_proba(x[test]), strict=True):
            rows.append(
                Prediction(
                    case_id=cases[index].case_id,
                    expected=cases[index].category,
                    scores=dict(zip(model.classes_, row.tolist(), strict=True)),
                    served_by="gliner-readout",
                )
            )
    return Predictions(
        dataset_version=dataset.version,
        split=split,
        kind=dataset.kind,
        catalog=catalog_codes,
        run={
            "model": "gliner-readout",
            "base_models": inputs,
            "folds_sha256": fingerprint(folds),
            "regularization_C": 0.5,
            "class_weight": "balanced",
            "features": "scaled log odds",
            "sklearn": version("scikit-learn"),
        },
        cases=sorted(rows, key=lambda c: c.case_id),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--variant", choices=("short", "contrast", "readout"), required=True)
    parser.add_argument("--split", choices=("tuning", "holdout", "exploratory"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=1)
    args = parser.parse_args()
    if args.variant == "readout":
        predictions = score_readout(args.dataset, args.split)
    else:
        if args.model is None:
            parser.error("--model is required for GLiNER inference")
        predictions = score(
            load_dataset(args.dataset), args.model, args.variant, args.split, args.batch_size
        )
    write_json(args.output, predictions.model_dump(mode="json"))
    print(f"Scored {len(predictions.cases)} cases with GLiNER {args.variant}.")


if __name__ == "__main__":
    main()
