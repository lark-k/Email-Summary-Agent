"""Request-only reference classifiers trained on the eight supported categories."""

import numpy as np
from scipy.linalg import solve
from sklearn.svm import SVC

from .settings import ACTIVE


def similarity(x, y):
    return (
        np.exp(-5 * np.maximum(1 - x @ y.T, 0))
        * np.any(x, axis=1)[:, None]
        * np.any(y, axis=1)[None, :]
    )


def get_matrix(docs, keys, opening=None):
    a, b = docs, keys
    core = similarity(a["ask"], b["ask"])
    op = similarity(a["opening"], b["opening"]) if opening is None else opening
    sub = similarity(a["subject"], b["subject"])
    words = a["indicators"] @ b["indicators"].T
    lang = a["local"] @ b["local"].T
    return dict(
        request=0.75 * core + 0.25 * core**2,
        mixed=0.4 * core + 0.17 * op + 0.1 * sub + 0.23 * words + 0.10 * lang,
        purchase=0.25 * core + 0.14 * op + 0.06 * sub + 0.35 * words + 0.2 * lang,
    )


def select(a, k):
    return {v: m[k] for v, m in a.items()}


def fit(kernel, t, groups):
    cls, ii, n = np.unique(t, return_counts=True, return_inverse=True)
    assert np.array_equal(cls, ACTIVE)
    _, iu, ng = np.unique(groups * 13 + t, return_counts=True, return_inverse=True)
    w = ng[iu] ** (-0.35) * (len(t) / (8 * n[ii])) ** 0.45
    lhs = (kernel.astype(float) + 1) + np.diag(0.35 / w)
    ridge = solve(lhs, np.eye(8)[ii], assume_a="pos")
    coef = np.zeros((len(t) + 1, len(ACTIVE)))
    for j, c in enumerate(ACTIVE):
        yes = c == t
        weights = (
            ng[iu] ** (-0.3)
            * np.where(yes, len(t) / (2 * yes.sum()), len(t) / (2 * (~yes).sum())) ** 0.65
        )
        fit = SVC(C=3.0, kernel="precomputed").fit(kernel.astype(float), yes, sample_weight=weights)
        coef[fit.support_, j] = fit.dual_coef_[0]
        coef[-1, j] = fit.intercept_[0]
    return ridge, coef


def predict(m, q, params, t):
    w, coef = params
    r = (q + 1) @ w
    margin = q @ coef[:-1] + coef[-1]
    # Neighbor scores ignore the test group by construction.
    near = np.stack([np.sort(q[:, t == k], axis=1)[:, -3:].mean(1) for k in ACTIVE], axis=1)
    return dict(
        svm=margin * 2.4,
        ridge=r * 5,
        near=near * 17,
        stack=1.45 * margin + 1.8 * r + 3 * near,
    )
