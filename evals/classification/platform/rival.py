"""Learned competing-category evidence. Adjustments affect admission only."""

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp, softmax

from .evidence import cues, evidence
from .risk import meaning
from .settings import ACTIVE
from .tiers import language

FAMILIES = np.array([0, 0, 0, 0, 0, 1, 1, 2, 3, 4, 4, 5])


STAGES = np.array([0, 0, 0, 0, 0, 1, 2, 0, 0, 1, 2, 0])


NAMES = ["align", "context", "detailed", "grouped", "recent", "shrink"]


CHOICES = [
    (False, 20.0, 0.0),
    (True, 32.0, 0.0),
    (True, 10.0, 0.0),
    (True, 18.0, 0.6),
    (False, 7.0, 0.3),
    (True, 55.0, 0.25),
]


def xmat(s, cols, z, new=None):
    """Counterfactual signals: what evidence would support each possible candidate?"""
    n = len(cols)
    p = s["p"]
    assert p.shape == (n, 12)
    out = []
    for c in range(12):
        group = FAMILIES[c]
        stage = STAGES[c]
        cand = dict(s, top=np.full(n, c))
        ev = evidence(cand, cols)
        cue = cues(cand)
        live, other = meaning(cand, z)
        score = p[:, c]
        mass = p[:, group == FAMILIES].sum(1)
        odds = np.log((score + 0.005) / (mass + 0.005))
        same = np.where(stage, p[:, stage == STAGES].sum(1), 0.0)
        votes = s["rank"][:, 0] == c
        center = score - 0.25
        v = [
            center,
            0.5 * odds,
            mass,
            same,
            live,
            live - other,
            0.35 * votes,
            center * live,
        ]
        v.extend([cue[k] for k in ("positive", "mismatch", "consistent", "conflict", "main")])
        v.extend(
            [
                ev[k]
                for k in (
                    "confirmed",
                    "valid",
                    "worry",
                    "collision",
                    "other",
                    "action",
                    "price",
                    "change",
                    "shift",
                    "case",
                )
            ]
        )
        if new is not None:
            alt = language(cand, new)
            v.extend(
                [
                    alt["choice"],
                    alt["life"],
                    alt["choice"] - alt["alternative"],
                    alt["choice"] * center,
                ]
            )
        v.extend([np.full(n, 0.75 * (j == c)) for j in range(12)])
        out.append(np.column_stack(v))
    small = np.stack(out, axis=1)
    # Only named evidence affects candidates, with shrinkage for class-specific terms.
    shared = np.column_stack(
        [
            cols * 0.37,
            np.column_stack(list(s["flags"].values())) * 0.36,
            z * 0.45,
            s["p"] * 0.55,
        ]
    )
    if new is not None:
        shared = np.column_stack([shared, new * 0.44])
    return np.log(p.clip(0.0001)), small, shared


def coeff(x, t, w, detail, pen):
    offset, d, z = x
    w = w / w.mean()
    gt = np.eye(12)[t]
    h = d.shape[-1]
    width = z.shape[1] if detail else 0

    def loss(v):
        a = offset + np.einsum("ncm,m->nc", d, v[:h])
        if detail:
            a += z @ v[h:].reshape(width, 12)
        L = w @ (logsumexp(a, axis=1) - a[np.arange(len(t)), t]) + 0.5 * pen * (v @ v)
        grad = (softmax(a, axis=1) - gt) * w[:, None]
        G = np.einsum("nc,ncm->m", grad, d)
        if detail:
            G = np.r_[G, (z.T @ grad).ravel()]
        return L, G + pen * v

    result = minimize(
        loss,
        np.zeros(h + 12 * width),
        method="L-BFGS-B",
        jac=True,
        options=dict(maxiter=180, ftol=1e-10),
    )
    assert result.success
    return result.x


def offset(x, b):
    _, d, z = x
    h = d.shape[-1]
    a = np.einsum("ncm,m->nc", d, b[:h])
    if len(b) > h:
        a += z @ b[h:].reshape(z.shape[1], 12)
    return a


ADDED = [
    "judge",
    "judge_safe",
    "discounted",
    "adjusted",
    "reserve_right",
    "source_confirm",
    "cluster",
    "adjusted_role",
    "confidence_mean",
    "primary_domain",
    "hostile",
    "rival_vote",
    "ask_gate",
    "fresh_read",
    "main_claim",
    "cautious_cluster",
    "doubt_amount",
    "second_trigger",
    "disagree",
    "branch",
    "preferred",
    "rival_budget",
    "strong_extra",
    "journal",
    "chances",
]


def secondary(s, core, r, cols, base, delta):
    # All probabilities below are cross-fitted model quantities. No labels or group indicators.
    c = s["top"]
    u = s["score"]
    orig = base["p"]
    idx = np.arange(len(c))
    mean_delta = np.mean(list(delta.values()), axis=0)
    qq = softmax(np.log(orig.clip(1e-12)) + mean_delta, axis=1)
    recent = softmax(np.log(orig.clip(1e-12)) + delta["recent"], axis=1)
    grouped = softmax(np.log(orig.clip(1e-12)) + delta["grouped"], axis=1)
    middle = np.mean([orig, qq, recent, grouped], axis=0)
    approved = np.mean([(v.argmax(1) == c) for v in [orig, qq, recent, grouped]], axis=0)
    score = middle[idx, c]
    lower = np.minimum.reduce([a[idx, c] for a in (orig, qq, recent, grouped)])
    others = middle.copy()
    others[idx, c] = 0
    sensitive = others[:, [7, 9, 10, 11]]
    weak = sensitive.sum(1)
    other = others.max(1)
    hard = others[:, 7] + 1.3 * others[:, 10] + 0.5 * others[:, 9] + 0.5 * others[:, 11]
    out = others.copy()
    inv = (c == 5) | (c == 6)
    tech = c <= 1
    quote = (c == 9) | (c == 10)
    out[tech, :2] = 0
    out[inv, 5:7] = 0
    out[quote, 9:11] = 0
    wide = out.sum(1)
    close = 1 - score - wide
    notes = evidence(s, cols)
    good = notes["valid"]
    flag = notes["worry"] | notes["shift"]
    action = notes["action"]
    confirmed = notes["confirmed"]
    conflict = notes["collision"]
    viable = good & ~(conflict & flag)
    care = cues(s)
    support = care["main"]
    plausible = ~quote | s["flags"]["qask"]
    dispute = notes["price"] | notes["other"]
    proof = confirmed & ~flag
    penalty = 0.35 * (1 - s["f"]) + 0.40 * s["spread"]
    vote = r["team"]
    base_ok = base["top"] == c
    limited = ~quote | (~conflict & plausible)
    scores = dict(
        judge=score,
        judge_safe=np.where(good & ~flag, score - 0.5 * hard, -1),
        discounted=score - 0.45 * weak - 0.30 * wide + 0.10 * support - penalty,
        adjusted=grouped[idx, c] - 0.6 * hard + 0.18 * close - 0.2 * flag,
        reserve_right=np.where(approved >= 0.75, score - 0.38 * hard, -1),
        source_confirm=np.where(viable, score + 0.12 * proof - 0.4 * hard - 0.1 * dispute, -1),
        cluster=np.where(good, lower + 0.32 * close - 0.8 * hard, -1),
        adjusted_role=np.where(
            limited,
            recent[idx, c] + 0.17 * support - 0.17 * care["mismatch"] - 0.65 * weak,
            -1,
        ),
        confidence_mean=0.35 * vote + 0.65 * score - 0.6 * hard,
        primary_domain=np.where(
            good & base_ok, score - 0.9 * wide + 0.20 * proof - 0.25 * dispute, -1
        ),
        hostile=np.where(
            good,
            score + 0.08 * action - 0.55 * weak - 0.20 * flag - 0.15 * conflict - 0.5 * penalty,
            -1,
        ),
        rival_vote=0.50 * vote + 0.24 * score + 0.26 * approved - 0.35 * weak - 0.12 * flag,
        ask_gate=np.where((r["ask_confirm"] > 0) | (vote > 0.7), score - 0.45 * hard, -1),
        fresh_read=np.where(plausible & (approved == 1), score - 0.4 * hard - 0.1 * conflict, -1),
        main_claim=np.where(
            good,
            score + 0.17 * proof - 0.15 * flag - 0.75 * wide + 0.12 * close - 0.08 * dispute,
            -1,
        ),
        cautious_cluster=np.where(viable, score - 0.5 * hard - 0.60 * penalty - 0.25 * dispute, -1),
        doubt_amount=np.where(
            ~notes["price"] | action,
            score + 0.2 * close - 1.2 * hard - 0.10 * dispute,
            -1,
        ),
        second_trigger=np.where((other <= 0.15) | proof, score - 0.4 * hard - 0.2 * flag, -1),
        disagree=np.where(base_ok & good, qq[idx, c] - 0.5 * weak - 0.2 * conflict, -1),
        branch=np.where(limited, 0.5 * score + 0.50 * approved - 0.6 * wide - penalty, -1),
        preferred=np.where(
            viable,
            score - 0.85 * hard - 0.25 * dispute - 0.15 * flag + 0.15 * action,
            -1,
        ),
        rival_budget=np.where(
            good,
            score
            - 0.4 * weak
            - 0.45 * hard
            - 0.35 * other
            + 0.15 * close
            + 0.15 * confirmed
            - penalty,
            -1,
        ),
        strong_extra=np.where(plausible & ~flag & (approved >= 0.75), score - 0.3 * weak, -1),
        journal=np.where(
            good & (core | confirmed | (vote >= 0.4)),
            score - 0.35 * hard - 0.15 * dispute,
            -1,
        ),
        chances=np.where(
            good & (~conflict | action),
            0.4 * u + 0.3 * recent[idx, c] + 0.3 * grouped[idx, c] - 0.45 * wide - 0.5 * penalty,
            -1,
        ),
    )
    assert list(scores) == ADDED
    return {k: np.where(s["eligible"] & (u >= 0.35), v, -1.0) for k, v in scores.items()}


def request_support(s, side):
    p = s["p"]
    c = s["top"]
    index = np.arange(len(p))
    u = s["score"]

    def expand(name):
        x = np.zeros_like(p)
        x[:, ACTIVE] = side[name]
        return x

    req = expand("request_stack")
    mixed = expand("mixed_stack")
    buy = expand("purchase_stack")
    price = buy[:, [9, 10]].sum(1)
    pay = buy[:, 5:7].sum(1)
    q = (mixed + buy) * 0.5
    v = q[index, c]
    r = req[index, c]
    opp = q.copy()
    opp[index, c] = 0
    doubt = opp.max(1)
    weak = opp[:, [7, 10, 9, 11]].sum(1)
    score = p.copy()
    score[index, c] = 0
    cost = 0.7 * score[:, [7, 10, 9, 11]].sum(1)
    h = s["flags"]
    doc = np.isin(c, [5, 6])
    quote = np.isin(c, [9, 10])
    rival = doc * (price - pay) + quote * (pay - price)
    ok = (~quote | h["qask"]) & ((c != 11) | h["demo"])
    result = dict(
        ask_base=0.75 * u + 0.25 * v,
        ask_read=0.7 * u + 0.3 * r,
        ask_agree=np.where(v >= doubt, u, -1),
        ask_confirm=np.where(ok & (v >= 0.25), u, -1),
        ask_proof=np.where(ok, u + 0.2 * (v - doubt) - cost, -1),
        ask_life=u - 0.25 * rival - 0.5 * cost - 0.35 * weak,
        ask_weak=u - 0.35 * weak - 0.6 * cost,
        ask_both=u + 0.14 * (v + r - 2 * doubt) - 0.55 * cost,
        ask_safe=np.where(ok & ((v > 0.4) | (r > 0.4)), u - 0.35 * cost, -1),
        ask_contra=np.where((rival < 0.2) & (doubt < 0.6), u - 0.7 * cost, -1),
    )
    return {
        name: np.where(s["eligible"] & (u >= 0.35), value, -1.0) for name, value in result.items()
    }
