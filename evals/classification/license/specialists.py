"""Binary LR heads using out-of-fold features from the training partition."""

import warnings

import numpy as np
import scipy.sparse as sp
from scipy.linalg import cholesky, solve_triangular
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import normalize

from . import review
from .settings import CFG, SCALE
from .solver import weights

PAIRS = [(3, 4), (2, 4)]


def mix(z):
    # Equal mixture of four regularization and weighting choices. For each base
    # head the divisor is an empirical logit scale, not a probability.
    return (z / SCALE[None, :, None]).mean(1) + np.asarray(CFG["bias"])


def structured(data, recipe, widths=None):
    blocks = []
    for name, f in recipe.items():
        X = data[name]
        if f > 0:
            X = normalize(X)
        if widths is not None:
            X = X[:, : widths[name]]
        blocks.append(X * abs(f))
    return sp.hstack(blocks, format="csr") if blocks else None


def columns(raw, cues, pair):
    a, b = pair
    avg = mix(raw)
    standard = raw / SCALE[None, :, None]
    diff = standard[:, :, a] - standard[:, :, b]
    gap = avg[:, a] - avg[:, b]
    third = np.max(np.delete(avg, [a, b], axis=1), axis=1)
    # All are observation-only inputs, including the prediction of the frozen review.
    p = review.classify(avg, cues)
    aux = np.column_stack([v for k, v in sorted(cues.items())])
    return np.column_stack(
        [
            avg,
            gap,
            avg[:, a] - third,
            avg[:, b] - third,
            diff,
            diff.std(1),
            np.abs(gap),
            np.clip(gap, -1, 1),
            aux,
            p == a,
            p == b,
        ]
    )


def fit_pair(features, labels, blocks, pair, c, weight):
    """Store the linear coefficient vector without the estimator object."""
    a, _ = pair
    use = np.isin(labels, pair)
    target = (labels[use] == a).astype(int)
    inputs = sp.hstack([features[use], blocks[use]], format="csr")
    model = LogisticRegression(
        C=c, solver="liblinear", tol=1e-6, max_iter=600, random_state=20261215
    )
    model.fit(inputs, target, sample_weight=weights(target, weight))
    if model.n_iter_.max() >= model.max_iter:
        raise ArithmeticError("License pair classifier failed to converge")
    return model.coef_[0], model.intercept_[0]


def score_pair(features, blocks, params):
    coeff, bias = params
    return sp.hstack([features, blocks], format="csr") @ coeff + bias


def subset(cues, take):
    return {k: v[take] for k, v in cues.items()}


def routes(p, avg, scores, pair, offset=0.0, buffer=0.0, top2=False):
    a, b = pair
    allow = np.isin(p, pair)
    if top2:
        allow &= np.minimum(avg[:, a], avg[:, b]) >= np.max(np.delete(avg, [a, b], axis=1), axis=1)
    z = scores + offset
    return np.where(allow & (np.abs(z) > buffer), np.where(z >= 0, a, b), p)


def local(raw, levels, pair):
    a, b = pair
    s = mix(raw)
    gap = s[:, a] - s[:, b]
    rows = []
    for z in levels:
        qa, qb = z[:, :, a], z[:, :, b]
        conf = np.maximum(qa, qb)
        diff = qa - qb
        match = conf[:, :3] > 0.75
        rows.extend(
            [
                (qa - 0.5) * 2,
                (qb - 0.5) * 2,
                diff * 5,
                conf * gap[:, None],
                match * gap[:, None],
                match,
            ]
        )
    return np.column_stack(rows)


def logistic(gram, tr, te, binary, c, *, export=False):
    """Exact features in the span of training examples, no evaluation landmarks."""
    assert len(binary) == len(tr) and not np.intersect1d(tr, te).size
    a = gram[np.ix_(tr, tr)].astype(float)
    a = (a + a.T) * 0.5
    a.flat[:: len(tr) + 1] += 2e-6
    x = cholesky(a, lower=True, check_finite=False).copy(order="C")
    mu = x.mean(0)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        lr = LogisticRegression(C=c, solver="lbfgs", tol=1e-8, max_iter=1000)
        lr.fit(x - mu, binary)
    if export:
        # L is the training Cholesky factor. A query q uses (L^-1 q - mu) @ beta.
        # Store L^-T beta so deployment needs just one cross-kernel product.
        beta = lr.coef_[0]
        dual = solve_triangular(x.T, beta, lower=False, check_finite=False)
        return dict(rows=tr, coef=dual, bias=lr.intercept_[0] - mu @ beta)
    z = solve_triangular(x, gram[np.ix_(te, tr)].T, lower=True, check_finite=False).T
    return lr.decision_function(z - mu)


SPECS = [
    {
        "event": ({"signals": -1.0}, 0.25, "none"),
        "timeline": ({"stages": 3.0, "signals": 1.5}, 1.0, "none"),
    },
    {
        "event": (
            {"signals": -1.0, "trajectory": 2.0, "placement": 2.0, "context": 2.0},
            0.25,
            "none",
        ),
        "timeline": ({"stages": 3.0, "signals": 1.5}, 0.1, "none"),
    },
]
