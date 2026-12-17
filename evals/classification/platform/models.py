"""Calibrated hierarchy, explicit business-vs-other gate and conditional probabilities."""

from dataclasses import dataclass

import numpy as np
from scipy.linalg import solve
from scipy.optimize import minimize
from scipy.special import expit, logsumexp, softmax
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.svm import SVC

from .settings import ACTIVE as NAMED
from .settings import CFG

TARGET = np.array([7, 10, 11])
KNOWN = NAMED
ACTIVE = np.r_[NAMED, 12]
FAMILY = np.array([0, 0, 0, 0, 0, 1, 1, 2, 2, 1, 1, 2, 3])


BILL = np.array([5, 6, 9, 10])


def sub(kernel, a, b):
    return np.asarray(kernel[np.ix_(a, b)], dtype=float, order="C")


def heads(prm, mix, action):
    x = np.column_stack([mix, np.ones(len(mix))])
    labels = prm["labels"]
    parents = softmax(x @ prm["family"], axis=1)
    tree = np.zeros((len(x), 13))
    for j in (0, 2):
        tree[:, labels[FAMILY[labels] == j]] = parents[:, [j]] * softmax(
            x @ prm[f"leaf{j}"], axis=1
        )
    tree[:, 12] = parents[:, 3]
    doc = softmax(x @ prm["doc"], axis=1)
    stage = softmax(x @ prm["stage"], axis=1)
    tree[:, BILL] = parents[:, [1]] * (doc[:, :, None] * stage[:, None, :]).reshape(-1, 4)
    ridge = np.full_like(tree, -100)
    ridge[:, labels] = (action + 1) @ prm["coef"]
    return np.log(tree + 1e-10), ridge


def combine(s, r, b, t, ratio=0.5, beta=0.5, iq=0.5, other=0, checks=(1.5, 0, 1.5, 0, 0, 1.5)):
    z = (1 - ratio) * s + ratio * r + beta * b + np.einsum("ibj,b->ij", t, checks)
    z[:, 7] += iq
    z[:, 12] += other
    return z


def folds(y, g, seed, k=5):
    f = np.full(len(y), -1)
    # Merge only for stratification to avoid a stratum with fewer examples than folds.
    z = np.where(np.bincount(y)[y] < k, 12, y)
    for j, (_, test) in enumerate(
        StratifiedGroupKFold(k, shuffle=True, random_state=seed).split(z, z, g)
    ):
        f[test] = j
    assert len(set(zip(g, f, strict=True))) == len(set(g)) and f.min() == 0
    return f


def supplement(z, heads, ec, cfg):
    # Treat relative scores around the highest known class as a common origin.
    top = z.argmax(1)
    rare = ~np.isin(top, ACTIVE)
    b = z[:, KNOWN]
    max0 = b.max(1, keepdims=True)
    w = cfg["w"]
    out = z.copy()
    if w and cfg["head"]:
        nz = sum(heads[k] - heads[k].max(1, keepdims=True) for k in cfg["head"]) / len(cfg["head"])
        out[:, KNOWN] = (1 - w) * b + w * (nz + max0)
    out += np.einsum("ijk,j->ik", ec, cfg["scale"])
    out[:, TARGET] += cfg["bias"]
    out[:, [2, 3, 4, 8]] = -100.0
    new = out.argmax(1)
    use = np.isin(top, TARGET) | np.isin(new, TARGET)
    if cfg["scope"] == "known":
        use &= (top != 12) & (new != 12)
    if cfg["scope"] == "trio":
        use = np.isin(top, TARGET) & np.isin(new, TARGET)
    if cfg["scope"] == "all":
        use[:] = True
    out[(~use) | rare] = z[(~use) | rare]
    return out


def gap(z):
    t = np.partition(z, -2, axis=1)
    return t[:, -1] - t[:, -2]


def rerank(z, heads, ec, cfg):
    s = supplement(z, heads, ec, cfg)
    if cfg.get("protect", 0):
        # The default can be retained if new evidence is weaker than the prior margin.
        p = z.argmax(1)
        q = s.argmax(1)
        m = p != q
        if cfg["rule"] == "outside":
            m &= ~(np.isin(p, TARGET) & np.isin(q, TARGET))
        if cfg["rule"] == "depart":
            m &= (p == 7) & ~np.isin(q, TARGET)
        if cfg["rule"] == "limited":
            m &= np.isin(p, [6, 7, 9, 12]) & ~(np.isin(p, TARGET) & np.isin(q, TARGET))
        if cfg["rule"] == "inquiry":
            m &= p == 7
        s[np.where(m)[0], p[m]] += gap(z)[m] * cfg["protect"]
    return s


def kernels(get):
    lex = 0.42 * get("aw") + 0.33 * get("ac") + 0.25 * get("ap")
    title = 0.6 * get("sw") + 0.4 * get("sc")
    body = 0.6 * get("ow") + 0.4 * get("oc")
    sem = 0.12 * get("e-title") + 0.28 * get("e-open") + 0.35 * get("e-thread")
    sig = 0.5 * (get("cue") + get("flow"))
    m = 0.33 * lex + 0.2 * (0.25 * title + 0.44 * body) + 0.30 * sem + 0.17 * sig
    act = 0.72 * m + 0.28 * get("intent")
    # Explicitly no date, ordinal, inbox, tracking number, or group weight as prediction variables.
    direct = get("direct")
    k = direct.shape[1]
    focus = (
        0.35 * direct
        + 0.25 * get("e-open")[: direct.shape[0], :k]
        + 0.20 * lex[: direct.shape[0], :k]
        + 0.12 * title[: direct.shape[0], :k]
        + 0.08 * sig[: direct.shape[0], :k]
    )
    return dict(
        mix=m,
        action=act,
        semantic=0.4 * get("e-open"),
        focus=focus,
        lex=lex,
        title=title,
        open=get("e-open"),
    )


def output(prm, k, signals, rows=None):
    # For online use k contains only the new query rows crossed with saved reference vectors.
    def sl(name):
        return signals[name] if rows is None else signals[name][rows]

    def rel(key, field):
        a = prm[field]
        return (
            np.ascontiguousarray(k[key][:, a], dtype=float)
            if rows is None
            else sub(k[key], rows, a)
        )

    def project(key, field, w):
        v = prm[w]
        return rel(key, field) @ v[:-1] + v[-1]

    tree, ridge_raw = heads(prm, rel("mix", "train"), rel("action", "train"))
    prior = combine(tree, ridge_raw, sl("bonus"), sl("changes"), **CFG["ensemble"])
    base = CFG["base"]
    check = np.einsum("ijk,j->ik", sl("rules"), base["scale"])
    text = project("mix", "named", "text")
    sem = project("semantic", "named", "sem")
    focus = project("focus", "named", "fo")
    facts = (rel("focus", "named") + 1) @ prm["factual"]
    bank = project("mix", "allnamed", "synthetic")
    gate = project("mix", "real", "any").ravel()
    gate_direct = project("focus", "real", "any_direct").ravel()
    scores = {}
    for name, sc in [("text", text), ("sem", sem), ("fo", focus)]:
        full = np.full_like(prior, -8.0)
        full[:, NAMED] = sc
        scores[name] = full
    padded = np.column_stack([bank, np.full(len(tree), -8.0)])
    z = prior.copy()

    refined = rerank(z, {"base_sem": sem, "local": text}, sl("rules"), base)
    # Nearest similarities are row-local features restricted to the training partition.
    sim = []
    for key in ["mix", "open", "title", "focus"]:
        values = rel(key, "real")
        for pos in [True, False]:
            v = values[:, prm["business"] == pos]
            sim.append(v.max(axis=1))
    scores.update(
        tree=tree,
        flat=ridge_raw,
        prior=prior,
        checks=check,
        corrected=refined,
        facts=facts,
        bank=padded,
        gate=np.column_stack([gate, gate_direct, *sim]),
    )
    return scores


def vectors(obj, names):
    out = []
    for k in names:
        v = obj[k][:, :12]
        # Collapse extreme unsupported tails from synthetic-only categories.
        delta = v - v.max(axis=1, keepdims=True)
        out.append(np.maximum(-7, delta))
    return np.stack(out, axis=2)


def fit_cond(obj, yy, keys, penalty=4, bias=5.0):
    sel = yy != 12
    x = vectors(obj, keys)[sel]
    n, k, r = x.shape
    gt = np.eye(k)[yy[sel]]
    reg = np.r_[np.full(r, penalty), np.full(k, bias)]

    def fun(w):
        score = x @ w[:r] + w[r:]
        term = logsumexp(score, axis=1)
        prob = np.exp(score - term[:, None])
        grad = prob - gt
        loss = term.sum() - (score * gt).sum() + 0.5 * np.dot(reg, w**2)
        return loss, np.r_[np.einsum("ij,ijk->k", grad, x), grad.sum(axis=0)] + reg * w

    result = minimize(
        fun,
        np.zeros(r + k),
        jac=True,
        method="L-BFGS-B",
        bounds=[(0.0, 4.0)] * r + [(None, None)] * k,
        options=dict(maxiter=300, ftol=1e-11),
    )
    assert np.isfinite(result.fun)
    return dict(names=list(keys), coef=result.x.tolist(), penalty=penalty, bias=bias)


def use_cond(model, raw):
    names = model["names"]
    k = len(names)
    v = vectors(raw, names)
    coef = np.asarray(model["coef"])
    return softmax(v @ coef[:k] + coef[k:], axis=1)


def gate_features(raw, style):
    base = raw["gate"]
    a = base[:, :2]
    if style == "simple":
        return a
    delta = []
    for k in ["tree", "flat", "prior", "corrected"]:
        z = raw[k]
        delta.append((z[:, :12].max(1) - z[:, 12]).clip(-10, 10))
    if style == "score":
        return np.column_stack([a, *delta])
    # Maximum similarity to known business and non-business data, not to the query itself.
    return np.column_stack([base, *delta])


def fit_gate(raw, yy, style="all", c=0.2):
    x = gate_features(raw, style)
    lr = LogisticRegression(C=c, max_iter=500, tol=1e-7).fit(x, yy != 12)
    return dict(style=style, c=c, coef=lr.coef_[0].tolist(), intercept=float(lr.intercept_[0]))


def use_gate(prm, raw):
    return expit(gate_features(raw, prm["style"]) @ np.asarray(prm["coef"]) + prm["intercept"])


SMALL = ("tree", "fo", "facts", "bank", "checks")
RULES = ("term", "commit", "doc", "policy", "money", "meeting", "support")


def prob(models, raw):
    return use_gate(models["gate"], raw), use_cond(models["conditional"], raw)


@dataclass
class TrainingSet:
    """First customer views, followed by synthetic training rows. Group IDs only affect fitting."""

    y: np.ndarray
    groups: np.ndarray
    size: int
    matrices: dict
    signals: dict
    cues: dict

    def parts(self, rows, seed):
        split = folds(self.y[rows], self.groups[rows], seed)
        return [(rows[split != i], rows[split == i]) for i in range(5)]

    def train(self, train_rows):
        y, g, k = self.y, self.groups, self.matrices
        syn = np.arange(self.size, len(y))

        def weight(a, p=0.25, sw=0.25):
            _, inv, n = np.unique(g[a] * 13 + y[a], return_inverse=True, return_counts=True)
            return n[inv] ** (-p) * np.where(a >= self.size, sw, 1.0)

        def svc(K, a, labels, classes, p=0.25, sw=0.30, c=3, bal=0.65):
            w = weight(a, p, sw)
            x = sub(K, a, a)
            out = np.zeros((len(a) + 1, len(classes)))
            for j, t in enumerate(classes):
                pos = labels == t
                if pos.sum() == 0:
                    out[-1, j] = -10.0
                    continue
                if pos.all():
                    out[-1, j] = 10.0
                    continue
                v = w.copy()
                for m in [pos, ~pos]:
                    v[m] *= (len(a) / (2 * m.sum())) ** bal
                model = SVC(kernel="precomputed", C=c, tol=0.001).fit(x, pos, sample_weight=v)
                out[model.support_, j] = 3 * model.dual_coef_[0]
                out[-1, j] = 3 * model.intercept_[0]
            return out

        def ridge(K, a, c=10, p=0.25, sw=0.1, bal=0.75):
            w = weight(a, p, sw)
            _, ii, n = np.unique(y[a], return_inverse=True, return_counts=True)
            w *= (len(a) / (len(n) * n[ii])) ** bal
            lhs = sub(K, a, a) + 1 + np.diag(1 / (c * w))
            return solve(lhs, 6 * np.eye(13)[y[a]], assume_a="pos")

        m = k["mix"]
        a = np.r_[train_rows, syn]
        b = train_rows[np.isin(y[train_rows], NAMED)]
        c = a[y[a] != 12]
        coef = dict(
            train=a,
            labels=np.arange(13),
            named=b,
            allnamed=c,
            real=train_rows,
            business=y[train_rows] != 12,
        )

        def tree(ix, labels):
            mat = svc(m, a[ix], labels, np.unique(labels), p=0.35)
            result = np.zeros((len(a) + 1, mat.shape[1]))
            result[ix] = mat[:-1]
            result[-1] = mat[-1]
            return result

        fam = FAMILY[y[a]]
        coef["family"] = tree(np.arange(len(a)), fam)
        for j in (0, 2):
            ix = np.where(fam == j)[0]
            coef[f"leaf{j}"] = tree(ix, y[a[ix]])
        ix = np.where(fam == 1)[0]
        for name, class_ids in [("doc", [9, 10]), ("stage", [6, 10])]:
            coef[name] = tree(ix, np.isin(y[a[ix]], class_ids).astype(int))
        coef["coef"] = ridge(k["action"], a)
        for key, field in (("mix", "text"), ("semantic", "sem"), ("focus", "fo")):
            coef[field] = svc(k[key], b, y[b], NAMED)
        coef["factual"] = ridge(k["focus"], b, c=3, p=0.4, bal=0.4)
        coef["synthetic"] = svc(k["mix"], c, y[c], np.arange(12), p=0.35)
        coef["any"] = svc(m, train_rows, (y[train_rows] != 12).astype(int), [1], p=0.3, bal=0.6)
        coef["any_direct"] = svc(
            k["focus"], train_rows, (y[train_rows] != 12).astype(int), [1], p=0.3, bal=0.6
        )
        return coef

    def scores(self, coef, rows):
        return {
            **output(coef, self.matrices, self.signals, rows),
            **{k: v[rows] for k, v in self.cues.items()},
        }

    def calibrate(self, rows, seed):
        """Learn both calibrators from predictions for groups left out of the inner folds."""
        blocks = []
        indices = []
        for a, b in self.parts(rows, seed):
            if np.intersect1d(self.groups[a], self.groups[b]).size:
                raise ValueError("Overlapping calibration groups")
            blocks.append(self.scores(self.train(a), b))
            indices.append(b)
        order = np.argsort(np.concatenate(indices))[np.argsort(np.argsort(rows))]
        raw = {k: np.concatenate([x[k] for x in blocks])[order] for k in blocks[0]}
        model = CFG["model"]
        gate = fit_gate(raw, self.y[rows], **CFG["gate"])
        cond = fit_cond(raw, self.y[rows], (*SMALL, *RULES, "proto"), model["reg"], model["bias"])
        return dict(gate=gate, conditional=cond)

    def fit(self, rows, seed):
        model = self.calibrate(rows, seed)
        return self.train(rows), model

    def member(self, j, updates):
        row = updates["row"]
        sets = [dict(fit=np.zeros(n), p=np.zeros((n, 12))) for n in [self.size, len(row)]]
        for i, (a, b) in enumerate(self.parts(np.arange(self.size), CFG["ensemble_seeds"][j])):
            trained, model = self.fit(a, CFG["inner_seed"] + 10 * j + i)
            sets[0]["fit"][b], sets[0]["p"][b] = prob(model, self.scores(trained, b))
            loc = np.flatnonzero(np.isin(row, b))
            if not len(loc):
                continue

            def take(key, positions=loc):
                return {k: v[positions] for k, v in updates[key].items()}

            data = {**output(trained, take("matrices"), take("signals")), **take("cues")}
            sets[1]["fit"][loc], sets[1]["p"][loc] = prob(model, data)
        return sets
