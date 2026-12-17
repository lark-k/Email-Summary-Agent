"""Score the frozen F94 folds with local multilingual E5 and multinomial regression."""

from __future__ import annotations

import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import numpy as np
import onnxruntime as ort
from evals.classifier_poc import Prediction, Predictions
from evals.poc_data import fingerprint, load_dataset, write_json
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import normalize
from tokenizers import Tokenizer

FILES = {
    "model_qint8_avx512_vnni.onnx": (
        "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"
    ),
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
MODEL = "e5-linear"


def encode(cases, checkpoint):
    for name, expected in FILES.items():
        with (checkpoint / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected E5 checkpoint file: {name}")
    tokenizer = Tokenizer.from_file(str(checkpoint / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=384)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    session = ort.InferenceSession(
        str(checkpoint / "model_qint8_avx512_vnni.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    names = {entry.name for entry in session.get_inputs()}
    vectors = []
    for case in cases:
        tokens = tokenizer.encode(f"query: {case.subject}\n{case.text}")
        fields = {
            "input_ids": tokens.ids,
            "attention_mask": tokens.attention_mask,
            "token_type_ids": tokens.type_ids,
        }
        feed = {k: np.array([fields[k]], dtype=np.int64) for k in names}
        # Each document is unpadded and runs independently of other split members.
        vectors.append(session.run(None, feed)[0][0].mean(axis=0))
    return normalize(np.asarray(vectors))


def run(args):
    dataset = load_dataset(args.run_dir / "dataset.json")
    split = json.loads((args.run_dir / "split.json").read_text(encoding="utf-8"))
    folds = split["folds"]
    tuning = [case for case in dataset.cases if case.split == "tuning"]
    if split["dataset_version"] != dataset.version or set(folds) != {c.case_id for c in tuning}:
        raise ValueError("Tuning members do not match the frozen folds")
    holdout = [case for case in dataset.cases if case.split == "holdout"]
    cases = tuning if args.split == "tuning" else tuning + holdout
    x = encode(cases, args.checkpoint)
    train_ids = np.arange(len(tuning))
    if args.split == "tuning":
        groups = np.array([folds[case.case_id] for case in tuning])
        splits = [(train_ids[groups != f], train_ids[groups == f]) for f in sorted(set(groups))]
    else:
        splits = [(train_ids, np.arange(len(tuning), len(cases)))]
    catalog = [c.code for c in dataset.categories]
    predictions = []
    for train, test in splits:
        center = x[train].mean(axis=0)
        model = LogisticRegression(C=8.0, max_iter=1000)
        model.fit(normalize(x[train] - center), [cases[i].category for i in train])
        if set(model.classes_) != set(catalog):
            raise ValueError("One or more classes are absent from the training fold")
        probabilities = model.predict_proba(normalize(x[test] - center))
        for i, row in zip(test, probabilities, strict=True):
            predictions.append(
                Prediction(
                    case_id=cases[i].case_id,
                    expected=cases[i].category,
                    scores=dict(zip(model.classes_, row.tolist(), strict=True)),
                    served_by=MODEL,
                )
            )
    run_info = {
        "model": MODEL,
        "checkpoint_sha256": FILES,
        "max_tokens": 384,
        "C": 8.0,
        "onnxruntime": ort.__version__,
        "scikit_learn": version("scikit-learn"),
        "input": "query: <subject> LF <body>",
        "pooling": "mean, normalize, train-center, normalize",
        "folds_sha256": fingerprint(folds),
    }
    result = Predictions(
        dataset_version=dataset.version,
        kind=dataset.kind,
        split=args.split,
        catalog=catalog,
        run=run_info,
        cases=sorted(predictions, key=lambda c: c.case_id),
    )
    write_json(args.run_dir / f"{MODEL}-{args.split}-scores.json", result.model_dump(mode="json"))


BLENDS = {
    "e5-word-char": ((MODEL, "linear-word-char"), (0.5, 0.5)),
    "lexical-gliner": (("lexical-svm", "gliner-readout"), (0.8, 0.2)),
}


def blend(run_dir: Path, split: str, model_name: str):
    """Combine aligned out-of-fold scores with fixed weights."""
    from evals.f94_thresholds import check_alignment

    dataset = load_dataset(run_dir / "dataset.json")
    names, weights = BLENDS[model_name]
    runs = [
        Predictions.model_validate_json((run_dir / f"{name}-{split}-scores.json").read_bytes())
        for name in names
    ]
    for item in runs:
        if item.split != split or item.kind != dataset.kind:
            raise ValueError("Incorrect split or data kind for fusion")
        check_alignment(dataset, item)
    left, right = runs
    if left.run["folds_sha256"] != right.run["folds_sha256"]:
        raise ValueError("The component models must use the same tuning folds")
    other = {case.case_id: case for case in right.cases}
    cases = [
        Prediction(
            case_id=c.case_id,
            expected=c.expected,
            served_by=model_name,
            scores={
                k: weights[0] * v + weights[1] * other[c.case_id].scores[k]
                for k, v in c.scores.items()
            },
        )
        for c in left.cases
    ]
    result = left.model_copy(
        update={
            "cases": cases,
            "run": {
                "model": model_name,
                "component_runs": [m.run for m in runs],
                "weights": list(weights),
            },
        }
    )
    write_json(run_dir / f"{model_name}-{split}-scores.json", result.model_dump(mode="json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--checkpoint", type=Path)
    modes.add_argument("--blend", nargs="?", const="e5-word-char", choices=tuple(BLENDS))
    parser.add_argument("--split", choices=("tuning", "holdout"), required=True)
    args = parser.parse_args()
    if args.blend:
        blend(args.run_dir, args.split, args.blend)
    else:
        run(args)
