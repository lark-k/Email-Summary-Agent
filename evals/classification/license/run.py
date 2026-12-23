"""Fit from prepared conversations and either evaluate fixed folds or score a new batch."""

from hashlib import sha256
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from ..common import bundle as storage
from ..common.data import dataset
from ..common.results import license_metrics
from . import encoding, features, train
from .settings import CFG


def _training(training, digest=None):
    rows, (labels, subtypes, folds) = dataset(training, "license", training=True, digest=digest)
    if set(labels) != set(range(5)) or len(np.unique(folds)) < 3:
        raise ValueError("License requires all five categories and at least three folds")
    for label in range(5):
        if len(np.unique(folds[labels == label])) < 3:
            raise ValueError("each category must be represented in at least three separate folds")
    invoice = (labels == 4) & np.char.startswith(subtypes, "Invoice")
    if len(np.unique(folds[invoice])) < 2:
        raise ValueError("include unclassified Invoice subtypes in at least two folds")
    return rows, labels, subtypes, folds


def run(training, inputs, models, jobs, *, export=None, bundle=None):
    checkpoint = models / "multilingual-e5-small"
    if inputs is not None:
        queries, _ = dataset(inputs, "license", training=False)
    with threadpool_limits(limits=1):
        if bundle is not None:
            fitted = storage.load(bundle, "license")
        else:
            digest = sha256() if export and isinstance(training, (str, Path)) else None
            rows, labels, subtypes, folds = _training(training, digest)
            evaluate = inputs is None and export is None
            vectors = encoding.embeddings(rows, checkpoint)
            data = features.build(rows, vectors, export=not evaluate)
            if evaluate:
                result = train.evaluate(data, labels, subtypes, folds, jobs)
                return license_metrics(labels, result["pred"])
            fitted = dict(
                reference=data.pop("reference"), params=train.fit(data, labels, subtypes, folds)
            )
            if export is not None:
                return storage.save(export, "license", fitted, training_digest=digest)
        vectors = encoding.embeddings(queries, checkpoint)
        query = features.build(queries, vectors, reference=fitted["reference"])
        result = train.predict(query, fitted["params"])
    return {
        "predictions": [
            dict(row=i, code=CFG["labels"][p], dispatch=bool(p != 4))
            for i, p in enumerate(result["pred"])
        ]
    }
