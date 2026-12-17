"""Batch solver for the same 90 strictly convex binary LR fits, used for repeated checks.

For speed, work in the span of centered training vectors X. Store the coefficient as
beta = X.T @ a and simultaneously store v = X @ beta. Each column has its own
gradient, conjugate direction, step, unpenalized intercept and stopping test. Only a
matrix multiply is shared. This avoids creating any landmarks from validation data.
The primary sklearn fits are a separate implementation used for cross-checks.
"""

import numpy as np
from scipy.special import expit, logit

from .settings import FIT, GRID, POWER


def weights(target, kind):
    p = target.mean()
    assert 0 < p < 1
    ratio = ((1 - p) / p) ** POWER[kind]
    return np.where(target, ratio, 1.0) / (p * ratio + 1 - p)


TOL = 1e-9


def centered(kernel, tr, te):
    assert not np.intersect1d(tr, te).size
    gram = kernel[np.ix_(tr, tr)].astype(np.float64)
    gram = (gram + gram.T) * 0.5
    gram.flat[:: len(tr) + 1] += FIT["diagonal_jitter"]
    cross = (kernel[np.ix_(te, tr)].astype(np.float64) + kernel[np.ix_(tr, te)].T) * 0.5
    center = gram.mean(0)
    gram -= center
    gram -= gram.mean(1, keepdims=True)
    cross -= center
    cross -= cross.mean(1, keepdims=True)
    return gram, cross, center


def dot(a, b):
    return np.einsum("ij,ij->j", a, b)


def line_search(score, direction, target, w, reg_slope, reg_curve, norm):
    """Safeguarded Newton search for zero directional derivative of logistic loss."""
    step = np.zeros_like(norm)
    low, high = step.copy(), np.full_like(step, np.inf)
    d2 = direction * direction
    for _ in range(50):
        p = expit(score + direction * step)
        slope = dot(direction, w * (p - target)) + reg_slope + step * reg_curve
        # At machine precision the two bracketing steps can become identical
        # before cancellation in the directional derivative reaches the target.
        bracketed = (high - low) <= 1e-12 * np.maximum(1, step)
        done = (abs(slope) <= 1e-3 * norm) | bracketed
        if done.all():
            return step
        curve = dot(d2, w * p * (1 - p)) + reg_curve
        low = np.where(slope <= 0, step, low)
        high = np.where(slope > 0, step, high)
        newton = step - slope / curve
        candidate = np.where((newton <= low) | (newton >= high), (low + high) * 0.5, newton)
        step = np.where(done, step, candidate)
    raise ArithmeticError(f"LR line search did not converge for {(~done).sum()} columns")


def batch_predict(kernel, tr, te, labels, grid=GRID, *, export=False):
    k, cross, center = centered(kernel, tr, te)
    n = len(k)
    w = np.column_stack([weights(labels == j, kind) for _, kind in grid for j in range(5)])
    target = np.tile(labels[:, None] == np.arange(5), (1, len(grid)))
    lam = np.repeat([1 / c for c, _ in grid], 5)
    # Objective per column: sum_i w_i log(1 + exp(-(2*y_i-1)*(v_i+b))) + ||beta||^2/(2*C).
    # Start with the weighted intercept. Rescale only its optimization direction.
    p = dot(target, w) / n
    b = logit(p)
    s2 = (lam + 0.5) / (n * p * (1 - p))
    a = np.zeros_like(w)
    v, d, dv, prev_v = (np.zeros_like(a) for _ in range(4))
    db, prev_b, prev_norm = np.zeros_like(b), np.zeros_like(b), np.ones_like(b)
    cols = np.arange(len(b))
    iters = np.zeros(len(b), int)
    coefs, bias = a.copy(), b.copy()
    w_all, t_all, reg_all = w, target, lam
    for it in range(FIT["max_iter"]):
        q = w * (expit(v + b) - target)
        ga, gv, gb = q + lam * a, k @ q + lam * v, q.sum(0)
        # ||X.T @ ga||^2 = ga.T @ gv. Check both coefficient and intercept gradients.
        energy = dot(ga, gv)
        residual = np.sqrt(np.maximum(0, energy) + gb**2) / n
        keep = residual > TOL
        if not keep.all():
            coefs[:, cols[~keep]], bias[cols[~keep]] = a[:, ~keep], b[~keep]
            iters[cols[~keep]] = it
            if not keep.any():
                break
            a, v, ga, gv, d, dv, prev_v, w, target = [
                np.ascontiguousarray(t[:, keep]) for t in (a, v, ga, gv, d, dv, prev_v, w, target)
            ]
            b, db, gb, prev_b, prev_norm, lam, s2, cols, energy = [
                t[keep] for t in (b, db, gb, prev_b, prev_norm, lam, s2, cols, energy)
            ]
        norm = energy + gb**2 * s2
        # Polak-Ribiere+ conjugate gradients with a restart if descent is too small.
        beta = np.clip((norm - dot(ga, prev_v) - gb * prev_b * s2) / prev_norm, 0, 5)
        beta[(dot(ga, dv) + gb * db) * beta >= 0.1 * norm] = 0
        d, dv, db = beta * d - ga, beta * dv - gv, beta * db - gb * s2
        prev_v, prev_b, prev_norm = gv, gb, norm
        step = line_search(v + b, dv + db, target, w, lam * dot(d, v), lam * dot(d, dv), norm)
        stuck = step == 0
        if stuck.any():
            # Near the optimum two ~1e-6 terms can cancel to ~1e-14. For a
            # zero-length step use the algebraically identical <a, Kd> instead
            # of <d, Ka>, so the derivative follows the gradient dot product.
            step[stuck] = line_search(
                v[:, stuck] + b[stuck],
                dv[:, stuck] + db[stuck],
                target[:, stuck],
                w[:, stuck],
                lam[stuck] * dot(a[:, stuck], dv[:, stuck]),
                lam[stuck] * dot(d[:, stuck], dv[:, stuck]),
                norm[stuck],
            )
        a += d * step
        v += dv * step
        b += db * step
    else:
        raise ArithmeticError("At least one binary logistic regression failed to converge")
    # Re-evaluate stationarity from the saved coefficients, independently of the recurrence.
    q = w_all * (expit(k @ coefs + bias) - t_all)
    gradient = q + coefs * reg_all
    norm2 = np.maximum(0, dot(gradient, k @ gradient)) + q.sum(0) ** 2
    if not np.all(np.sqrt(norm2) / n <= 1.02 * TOL):
        raise ArithmeticError("Recomputed residual exceeds tolerance")
    if export:
        return dict(center=center, coefs=coefs, bias=bias)
    out = cross @ coefs + bias
    assert np.isfinite(out).all()
    return out.reshape(len(te), len(grid), 5).transpose(1, 0, 2), iters.reshape(-1, 5)


def predict_kernel(cross, params):
    values = cross.astype(float) - params["center"]
    values -= values.mean(1, keepdims=True)
    scores = values @ params["coefs"] + params["bias"]
    return scores.reshape(len(cross), -1, 5).transpose(1, 0, 2)
