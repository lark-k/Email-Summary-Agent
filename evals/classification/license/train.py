"""Fit the frozen LR ensemble. Outer validation rows never enter an inner training split."""

import logging
from itertools import product

import numpy as np
from joblib import Parallel, delayed
from threadpoolctl import threadpool_limits

from . import review, routing
from .settings import BASIS, CFG, FIT, GRID, SETTINGS
from .solver import batch_predict, predict_kernel
from .specialists import (
    PAIRS,
    SPECS,
    columns,
    fit_pair,
    local,
    logistic,
    mix,
    score_pair,
    structured,
    subset,
)


def _choose(y, candidates):
    def quality(pred):
        cm = np.bincount(5 * y + pred, minlength=25).reshape(5, 5)
        f = 2 * cm.diagonal()[:4] / np.maximum(1, (cm.sum(0) + cm.sum(1))[:4])
        return f.mean(), f.min(), -cm[4, :4].sum()

    return max(enumerate(candidates), key=lambda item: quality(item[1]))[0]


def _vote(y, raw, cues, training):
    """Calibration of the independent tiebreaker uses inner out-of-fold predictions only."""
    config = CFG["selection"]
    shifts = [
        np.array([a, 0, 0, b, 0])
        for a, b in product(config["activation_offsets"], config["renewal_offsets"])
    ]
    scales = config["review_logit_scale"]
    inner = raw[: len(GRID), training]
    j = _choose(y, (scores.argmax(1) for scores in inner))
    shift = shifts[_choose(y, ((inner[j] + s).argmax(1) for s in shifts))]
    c = subset(cues, training)
    scale = scales[_choose(y, (review.classify((inner[j] + shift) / s, c) for s in scales))]
    return j, shift, scale


def _links(similarity, train, query, labels):
    cols = []
    for code in range(5):
        ids = train[labels == code]
        count = min(len(ids), 10)
        if not count:
            raise ValueError("Each inner training set needs all five License labels.")
        part = np.partition(similarity[np.ix_(query, ids)], -count, axis=1)[:, -count:]
        part.sort(axis=1)
        cols.append(np.column_stack([part[:, -1], part[:, -3:].mean(1), part.mean(1), part.std(1)]))
    return np.stack(cols, axis=2)


def _design(data, raw, links, rows, widths=None):
    """Build the four pairwise designs and the local-neighbour renewal design."""
    core = raw[[SETTINGS.index(v) for v in BASIS]].transpose(1, 0, 2)[rows]
    cues = subset(data["cues"], rows)
    blocks = subset(data["blocks"], rows)
    for pair, recipes in zip(PAIRS, SPECS, strict=True):
        features = columns(core, cues, pair)
        for recipe, c, weight in recipes.values():
            yield features, structured(blocks, recipe, widths), pair, c, weight
    neighbor = np.column_stack(
        [columns(core, cues, PAIRS[0]), local(core, [links[rows]], PAIRS[0])]
    )
    recipe = dict.fromkeys(("signals", "stages", "intent", "resolution"), 2.0)
    yield neighbor, structured(blocks, recipe, widths), PAIRS[0], 2.0, "none"


def _pairs(designs, params):
    a, b, c, d, near = [score_pair(f, x, p) for (f, x, *_), p in zip(designs, params, strict=True)]
    return np.column_stack([np.mean([a, b, near], axis=0), np.mean([c, d], axis=0)])


def _review_heads(data, train, test, y, subtypes, export):
    masks = routing.negative_masks(y, subtypes, subset(data["signals"], train))
    heads = {}
    for key, (label, negative) in masks.items():
        positive = y == label
        take = positive | ((y == 4) & negative)
        target = positive[take].astype(int)
        if len(np.unique(target)) != 2:
            raise ValueError(f"Missing training positives or subtype negatives for {key}.")
        values = {
            v: logistic(data[v], train[take], test, target, CFG["review_c"], export=export)
            for v in routing.VIEWS
        }
        heads[key] = values if export else np.mean(list(values.values()), axis=0)
    return heads


def _finish(data, rows, raw, expanded, vote_params, pairs, heads):
    core = mix(raw[[SETTINGS.index(v) for v in BASIS]].transpose(1, 0, 2)[rows])
    sem = np.mean(expanded / np.array(CFG["context_scales"])[:, None, None], axis=0) + CFG["bias"]
    j, shift, scale = vote_params
    cues = subset(data["cues"], rows)
    vote = review.classify((raw[j, rows] + shift) / scale, cues)
    has = data["has"][rows]
    initial = routing.initial(
        core, sem, pairs, vote, cues, [subset(m, rows) for m in data["flags"]], has
    )
    pred = routing.apply(initial, subset(data["signals"], rows), has, heads)
    return dict(
        pred=pred,
        initial=initial,
        scores=(core + sem) * 0.5,
        pairs=pairs,
        heads=np.column_stack([heads[k] for k in routing.HEADS]),
    )


EXTRA = list(product([30, 300, 1000, 3000, 10000], FIT["weights"]))


def _merge(normal, extended):
    indexes = [EXTRA.index(option) for option in SETTINGS[len(GRID) :]]
    return np.concatenate([normal, extended[indexes]])


def predict_fold(data, train, test, y, subtypes, inner, similarity=None):
    """Only y and subtypes for train are accepted. Inner fold IDs are relative to train."""
    if (
        not len(test)
        or np.intersect1d(train, test).size
        or len(y) != len(train)
        or len(subtypes) != len(y)
    ):
        raise ValueError(
            "Expected disjoint, nonempty train and test partitions and train labels only."
        )
    if len(inner) != len(train) or len(set(inner)) < 2:
        raise ValueError("At least two inner folds are required.")
    k = data["action"]
    if similarity is None:
        scale = np.sqrt(np.maximum(k.diagonal(), 0.0001))
        similarity = np.clip(k / scale[None, :] / scale[:, None], -1.0, 1.0)
    return _fit(data, train, test, y, subtypes, inner, similarity, export=False)


def _fit(data, train, test, y, subtypes, inner, similarity, *, export):
    k = data["action"]
    raw = np.full((len(SETTINGS), len(k), 5), np.nan)
    links = np.full((len(k), 4, 5), np.nan)
    for tag in np.unique(inner):
        keep = inner != tag
        a, b = train[keep], train[~keep]
        links[b] = _links(similarity, a, b, y[keep])
        # Preserve both solver batches, including the unused grid columns. Regrouping
        # columns changes low-order convergence of weakly regularized heads.
        normal, _ = batch_predict(k, a, b, y[keep], GRID)
        extended, _ = batch_predict(k, a, b, y[keep], EXTRA)
        raw[:, b] = _merge(normal, extended)

    vote = _vote(y, raw, data["cues"], train)
    pair_models = [
        fit_pair(f, y, x, pair, c, weight)
        for f, x, pair, c, weight in _design(data, raw, links, train)
    ]
    heads = _review_heads(data, train, test, y, subtypes, export)
    main = batch_predict(k, train, test, y, GRID, export=export)
    more = batch_predict(k, train, test, y, EXTRA, export=export)
    context = batch_predict(data["semantic"], train, test, y, CFG["context_basis"], export=export)
    if export:
        return dict(
            main=main,
            more=more,
            context=context,
            vote=vote,
            heads=heads,
            pairs=pair_models,
            labels=y,
            scale=np.sqrt(np.maximum(k.diagonal(), 0.0001)),
            widths={k: x.shape[1] for k, x in data["blocks"].items()},
        )
    raw[:, test] = _merge(main[0], more[0])
    links[test] = _links(similarity, train, test, y)
    pairs = _pairs(_design(data, raw, links, test), pair_models)
    return _finish(data, test, raw, context[0], vote, pairs, heads)


def fit(data, labels, subtypes, folds):
    logging.getLogger(__name__).info("License: fitting deployment parameters")
    rows = np.arange(len(labels))
    action = data["action"]
    scale = np.sqrt(np.maximum(action.diagonal(), 0.0001))
    similarity = np.clip(action / scale[None, :] / scale[:, None], -1.0, 1.0)
    return _fit(data, rows, np.array([], int), labels, subtypes, folds, similarity, export=True)


def predict(data, params):
    action = data["action"]
    rows = np.arange(len(action))
    raw = _merge(predict_kernel(action, params["main"]), predict_kernel(action, params["more"]))
    context = predict_kernel(data["semantic"], params["context"])
    scale = np.sqrt(np.maximum(data["diagonal"], 0.0001))
    sim = np.clip(action / params["scale"][None, :] / scale[:, None], -1.0, 1.0)
    y = params["labels"]
    links = _links(sim, np.arange(len(y)), rows, y)
    pairs = _pairs(_design(data, raw, links, rows, params["widths"]), params["pairs"])
    heads = {
        key: np.mean(
            [data[v][:, p["rows"]] @ p["coef"] + p["bias"] for v, p in values.items()], axis=0
        )
        for key, values in params["heads"].items()
    }
    return _finish(data, rows, raw, context, params["vote"], pairs, heads)


def evaluate(data, labels, subtypes, folds, jobs=1):
    """Evaluate every row once with identical inner/outer fold isolation."""
    if set(labels) != set(range(5)) or len(folds) != len(labels) or len(set(folds)) < 3:
        raise ValueError("Expected five labels and at least three outer folds.")
    k = data["action"]
    scale = np.sqrt(np.maximum(k.diagonal(), 0.0001))
    similarity = np.clip(k / scale[None, :] / scale[:, None], -1.0, 1.0)

    def fit(i):
        logging.getLogger(__name__).info("License: validating fold %s", i)
        train, test = np.flatnonzero(folds != i), np.flatnonzero(folds == i)
        return test, predict_fold(
            data, train, test, labels[train], subtypes[train], folds[train], similarity
        )

    with threadpool_limits(limits=1):
        runs = Parallel(n_jobs=jobs, prefer="threads")(delayed(fit)(i) for i in np.unique(folds))
    indexes = np.argsort(np.concatenate([ix for ix, _ in runs]))
    return {k: np.concatenate([a[k] for _, a in runs])[indexes] for k in runs[0][1]}
