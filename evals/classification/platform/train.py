"""Group-isolated fitting of the platform ensemble and its two evidence models."""

import logging

import numpy as np
from joblib import Parallel, delayed
from scipy.special import softmax
from threadpoolctl import threadpool_limits

from . import admission, followup, gate, models, requests, rival
from .settings import ACTIVE, CFG

SEED = 20261217


def _take(data, idx):
    return {k: v[idx] for k, v in data.items()}


def _profile(data, extra):
    return rival.xmat(
        gate.profile(data, extra["flags"]), extra["markers"], extra["language"], extra["questions"]
    )


def calibration_member(ds, rows, fold, j):
    """An independent grouped cross-fit entirely inside the rival model's training partition."""
    seed = SEED + 43000 + fold * 4000 + j * 12
    values = dict(fit=np.zeros(ds.size), p=np.zeros((ds.size, 12)))
    for i, (a, b) in enumerate(ds.parts(rows, seed)):
        trained, model = ds.fit(a, seed + i + 1)
        values["fit"][b], values["p"][b] = models.prob(model, ds.scores(trained, b))
    return {k: v[rows] for k, v in values.items()}


def _stack(items):
    return {k: np.stack([v[k] for v in items]) for k in items[0]}


def fit_rival(ds, rows, profile):
    good = ds.y[rows] != 12
    idx = rows[good]
    x = [m[good] for m in profile]
    _, inv, n = np.unique(ds.groups[idx], return_inverse=True, return_counts=True)
    return {
        key: rival.coeff(x, ds.y[idx], n[inv].astype(float) ** (-power), detail, pen)
        for key, (detail, pen, power) in zip(rival.NAMES, rival.CHOICES, strict=True)
    }


def rival_scores(ds, first, profiles, jobs):
    outputs = [{k: np.zeros((len(loc), 12)) for k in rival.NAMES} for loc, _ in profiles]
    for fold, (a, b) in enumerate(ds.parts(np.arange(ds.size), SEED + 41700)):
        logging.getLogger(__name__).info("Platform rival calibration %d/5", fold + 1)
        with threadpool_limits(limits=1):
            members = Parallel(n_jobs=jobs, prefer="threads")(
                delayed(calibration_member)(ds, a, fold, j)
                for j in range(len(CFG["ensemble_seeds"]))
            )
        train = _profile(_stack(members), _take(first, a))
        coef = fit_rival(ds, a, train)
        for (rows, x), out in zip(profiles, outputs, strict=True):
            use = np.flatnonzero(np.isin(rows, b))
            cols = [v[use] for v in x]
            for key, v in coef.items():
                out[key][use] = rival.offset(cols, v)
    return outputs


def request_scores(ds, first, later, row, opening=None):
    """Eight grouped partitions. Only training-fold reference examples enter each classifier."""
    ids = np.arange(ds.size)
    refs = ids[np.isin(ds.y[ids], ACTIVE)]
    focus = requests.select(first, refs)
    start = requests.get_matrix(first, focus)
    inputs = [(ids, start)]
    if len(row):
        op = opening[:, refs] if opening is not None else None
        inputs.append((row, requests.get_matrix(later, focus, op)))
    result = [{k + "_stack": np.zeros((len(loc), len(ACTIVE))) for k in start} for loc, _ in inputs]
    for j in range(8):
        for a, b in ds.parts(ids, SEED + 114000 + j):
            ix = a[np.isin(ds.y[a], ACTIVE)]
            anchor = np.searchsorted(refs, ix)
            for key, m in start.items():
                model = requests.fit(m[np.ix_(ix, anchor)], ds.y[ix], ds.groups[ix])
                for (rows, values), answer in zip(inputs, result, strict=True):
                    mask = np.flatnonzero(np.isin(rows, b))
                    if not len(mask):
                        continue
                    q = values[key][np.ix_(mask, anchor)]
                    stack = requests.predict(key, q, model, ds.y[ix])["stack"]
                    answer[key + "_stack"][mask] += softmax(stack, axis=1) / 8
    return result


def assemble(inputs, extras, offsets, request, keys, row, turn, latest):
    first = admission.score(inputs[0], extras[0], offsets[0], request[0], keys)
    if len(row):
        later = admission.score(
            inputs[1], extras[1], offsets[1], request[1], keys[row], follow=True
        )
        seq = admission.sequence(first, later, row, turn, latest)
    else:
        seq = {"a_" + k: v for k, v in first.items()}
        seq.update(idx=np.arange(len(keys)), row=row, turn=turn)
    return seq, followup.replay(seq, CFG["settings"])


def evaluate(ds, updates, extras, request, keys, latest, jobs=1):
    row = updates["row"]
    with threadpool_limits(limits=1):
        logging.getLogger(__name__).info("Platform: grouped model evaluation")
        runs = Parallel(n_jobs=jobs, prefer="threads")(
            delayed(ds.member)(j, updates) for j in range(len(CFG["ensemble_seeds"]))
        )
        inputs = [_stack(part) for part in zip(*runs, strict=True)]
        scores = request_scores(ds, *request, row, updates.get("matrices", {}).get("open"))
        profiles = [(np.arange(ds.size), _profile(inputs[0], extras[0]))]
        if len(row):
            profiles.append((row, _profile(inputs[1], extras[1])))
        offsets = rival_scores(ds, extras[0], profiles, jobs)
        return assemble(inputs, extras, offsets, scores, keys, row, updates["turn"], latest)


def fit(ds, train_extra, train_request, jobs=1):
    """Calibrators use separate splits. All 20 members share the full-data base fit."""
    rows = np.arange(ds.size)
    seeds = range(len(CFG["ensemble_seeds"]))
    with threadpool_limits(limits=1):
        logging.getLogger(__name__).info("Platform: fitting deployment calibrators")
        calibrated = Parallel(n_jobs=jobs, prefer="threads")(
            delayed(ds.calibrate)(rows, CFG["inner_seed"] + 10 * j) for j in seeds
        )
        calibration = Parallel(n_jobs=jobs, prefer="threads")(
            delayed(calibration_member)(ds, rows, 0, j) for j in seeds
        )
        coefs = fit_rival(ds, rows, _profile(_stack(calibration), train_extra))
        ids = rows[np.isin(ds.y[rows], ACTIVE)]
        anchor = requests.select(train_request, ids)
        labels = ds.y[ids]
        fits = {
            k: requests.fit(m, labels, ds.groups[ids])
            for k, m in requests.get_matrix(anchor, anchor).items()
        }
        return dict(
            base=ds.train(rows),
            calibrated=calibrated,
            rival=coefs,
            anchor=anchor,
            labels=labels,
            requests=fits,
        )


def predict(params, views, extras, request, keys, row, turn, latest):
    inputs, offsets, scores = [], [], []
    with threadpool_limits(limits=1):
        for view, extra, query in zip(views, extras, request, strict=True):
            raw = {
                **models.output(params["base"], view["matrices"], view["signals"]),
                **view["cues"],
            }
            members = [models.prob(m, raw) for m in params["calibrated"]]
            data = _stack([dict(fit=f, p=p) for f, p in members])
            inputs.append(data)
            x = _profile(data, extra)
            offsets.append({k: rival.offset(x, c) for k, c in params["rival"].items()})
            matrices = requests.get_matrix(query, params["anchor"])
            scores.append(
                {
                    k + "_stack": softmax(
                        requests.predict(k, q, params["requests"][k], params["labels"])["stack"],
                        axis=1,
                    )
                    for k, q in matrices.items()
                }
            )
    return assemble(inputs, extras, offsets, scores, keys, row, turn, latest)
