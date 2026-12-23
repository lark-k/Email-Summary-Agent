"""Orchestrate first-contact training, prefix scoring and unlocked customer updates."""

import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from ..common import bundle as storage
from ..common.data import dataset
from ..common.results import platform_metrics
from . import features, followup, intent, models, train
from .encoding import Encoder
from .settings import ACTIVE, CFG, CODES


def supplement():
    """Only the fictional examples are shipped. They are never in an evaluation fold."""
    path = Path(__file__).with_name("synthetic.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    labels = np.array([row.pop("label") for row in rows])
    if not np.array_equal(np.bincount(labels), np.full(13, 20)):
        raise ValueError("unexpected synthetic support set")
    return [dict(**row, replies=[]) for row in rows], labels


def training_set(labels, groups, supplement_labels, data):
    n = len(labels)
    other_groups = groups.max() + 1 + np.arange(len(supplement_labels))
    return models.TrainingSet(
        np.r_[labels, supplement_labels], np.r_[groups, other_groups], n, **data
    )


def _predict_output(seq, result, locked):
    rows = []
    for i, code in enumerate(result["code"]):
        if locked[i]:
            rows.append(dict(row=i, locked=True, automatic=False))
            continue
        rows.append(
            dict(
                row=i,
                locked=False,
                first=CODES[seq["a_code"][i]],
                first_automatic=bool(seq["a_auto"][i]),
                latest=CODES[code],
                automatic=bool(result["auto"][i]),
                ever_queued=bool(result["ever_pilot"][i]),
                review=bool(not result["auto"][i] and not result["keep"][i]),
                updates=[],
            )
        )
    events = result["events"]
    for j, i in enumerate(seq["row"]):
        if not locked[i]:
            rows[i]["updates"].append(
                dict(
                    turn=int(seq["turn"][j]),
                    code=CODES[events["next"][j]],
                    automatic=bool(events["after_auto"][j]),
                    reason=int(events["reason"][j]),
                )
            )
    return {"predictions": rows}


def _prepare(encoder, prototypes, docs, real, reference=None, *, follow=False):
    vectors = features.encode_views(docs, real, encoder, follow=follow)
    with threadpool_limits(limits=1):
        return features.prepare(docs, real, vectors, prototypes, reference)


def _train(rows, labels, groups, keys, encoder, jobs, evaluate):
    prototypes = encoder.embed([(v[0], text) for v in intent.HINTS for text in v[1:]])
    first, later, current, row, turn = features.windows(rows)
    synthetic, y = supplement()
    reference, data, extra, request = _prepare(encoder, prototypes, first + synthetic, len(first))
    ds = training_set(labels, groups, y, data)
    if not evaluate:
        # The request model stores its own anchors. Only the three document views
        # are needed to cross new messages with the training examples.
        del reference[2]["ask"]
        return dict(
            prototypes=prototypes, reference=reference, params=train.fit(ds, extra, request, jobs)
        )
    updates = dict(row=row, turn=turn)
    later_extra = later_request = latest = None
    if later:
        _, values, later_extra, later_request = _prepare(
            encoder, prototypes, later, len(later), reference, follow=True
        )
        updates.update(values)
        latest = features.latest(current)
    seq, res = train.evaluate(
        ds, updates, [extra, later_extra], [request, later_request], keys, latest, jobs
    )
    return platform_metrics(labels, seq, res)


def score_prefixes(fitted, queries, keys, encoder):
    first, later, current, row, turn = features.windows(queries)
    views, extras, requests = [], [], []
    for docs, follow in [(first, False), (later, True)]:
        if not docs:
            continue
        _, view, extra, side = _prepare(
            encoder, fitted["prototypes"], docs, len(docs), fitted["reference"], follow=follow
        )
        views.append(view)
        extras.append(extra)
        requests.append(side)
    latest = features.latest(current) if current else None
    return train.predict(fitted["params"], views, extras, requests, keys, row, turn, latest)


def _infer(fitted, queries, keys, locked, encoder):
    seq, result = score_prefixes(fitted, queries, keys, encoder)
    if locked.any():
        result = followup.replay(seq, CFG["settings"], locked=locked)
    return _predict_output(seq, result, locked)


def run(training, inputs, model_root, jobs, *, export=None, bundle=None):
    if inputs is not None:
        queries, (query_keys, locked) = dataset(inputs, "platform", training=False)
    if bundle is not None:
        fitted = storage.load(bundle, "platform")
        encoder = Encoder(model_root)
    else:
        digest = sha256() if export and isinstance(training, (str, Path)) else None
        rows, (keys, labels, groups) = dataset(training, "platform", training=True, digest=digest)
        for code in [*ACTIVE, 12]:
            if len(np.unique(groups[labels == code])) < 5:
                raise ValueError(
                    f"expected at least five distinct training groups for {CODES[code]}"
                )
        if inputs is not None and np.intersect1d(keys, query_keys).size:
            raise ValueError("training and query keys must be disjoint")
        encoder = Encoder(model_root)
        evaluate = inputs is None and export is None
        fitted = _train(rows, labels, groups, keys, encoder, jobs, evaluate)
        if evaluate:
            return fitted
        if export is not None:
            return storage.save(export, "platform", fitted, training_digest=digest)
    return _infer(fitted, queries, query_keys, locked, encoder)
