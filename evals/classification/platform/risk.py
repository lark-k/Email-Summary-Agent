"""Support for the leading category. Never modify the probabilities shown to a reviewer."""

import numpy as np

from .gate import check, compare, pass_check, rules

SIMPLE = [
    "level",
    "minimum",
    "separation",
    "stable",
    "consensus",
    "fit",
    "evidence",
    "phase",
]


BOUNDARY = [
    "competing",
    "protect",
    "family",
    "fragile",
    "reserve",
    "support",
    "affirm",
    "evidence_gap",
    "robust",
    "stage_gap",
    "rival_cap",
    "reroute",
]


LANGUAGE = ["meaning", "conflict", "semantic_safe", "semantic_stage"]


def terms(s):
    a = s["flags"]
    c = s["top"]
    tech = c <= 1
    invoice = (c == 5) | (c == 6)
    quote = (c == 9) | (c == 10)
    specific = a["askdemo"] | a["qask"] | a["iask"] | a["pay"] | a["fault"]
    transaction = a["iask"] | a["pay"] | a["commit"] | a["ifile"]
    life = ((c == 9) & a["ext"]) | ((c == 10) & (~a["ext"] | a["more"]))
    affirm = (
        (tech & a["fault"])
        | (invoice & transaction)
        | (quote & a["qask"] & life)
        | ((c == 7) & (a["question"] | a["decline"]) & ~specific)
        | ((c == 11) & (a["askdemo"] | (a["demo"] & a["book"])))
    )
    conflict = (
        (tech & (a["askdemo"] | a["qask"] | transaction | a["question"] & ~a["fault"]))
        | (
            invoice
            & (
                a["askdemo"]
                | a["fault"]
                | a["decline"]
                | ((a["qask"] | a["discount"] | a["question"]) & ~transaction)
            )
        )
        | (
            quote
            & (~life | a["decline"] | a["iask"] | a["pay"] | a["ifile"] | a["fault"] | a["askdemo"])
        )
        | ((c == 7) & specific)
        | ((c == 11) & (a["qask"] | a["fault"] | transaction | ~a["demo"]))
    )
    return affirm, conflict


def meaning(s, zz):
    # Five label-free questions. Each answer is a probability from the frozen local model.
    assert zz.shape == (len(s["top"]), 19)
    (
        front,
        deal,
        info,
        other,
        rfq,
        buy,
        general,
        none,
        old,
        new,
        anyterm,
        demo,
        trial,
        question,
        fix,
        elsewhere,
        desktop,
        enterprise,
        nosupport,
    ) = zz.T
    expected = np.stack(
        [
            0.4 * front + 0.3 * fix + 0.3 * desktop,
            0.4 * front + 0.3 * fix + 0.3 * enterprise,
            other,
            other,
            other,
            0.2 * deal + 0.55 * buy + 0.25 * old,
            0.2 * deal + 0.55 * buy + 0.25 * new,
            0.25 * info + 0.25 * general + 0.5 * question,
            trial,
            0.2 * deal + 0.55 * rfq + 0.25 * old,
            0.2 * deal + 0.55 * rfq + 0.25 * new,
            0.2 * info + 0.8 * demo,
        ],
        axis=1,
    )
    yes = expected[np.arange(len(zz)), s["top"]]
    alternatives = expected.copy()
    alternatives[np.arange(len(zz)), s["top"]] = 0
    return yes, alternatives.max(1)


def bank(s, data, core, z=None):
    c = s["top"]
    p = s["p"]
    u = s["score"]
    n = len(c)
    at = np.arange(n)
    p2 = s["two"]
    gap = s["gap"]
    f = s["f"]
    h = s["flags"]
    flags = np.column_stack(list(h.values()))
    safe = pass_check("evidence", check(c, flags))
    phase = rules(f, p, flags, s["spread"], s["vote"], compare()["stage"])
    parts = data["p"].reshape(4, 5, n, 12).mean(1)
    part_top = parts[:, at, c]
    low = part_top.min(axis=0)
    opposition = p.copy()
    opposition[at, c] = 0
    weak = opposition[:, [7, 9, 10, 11]]
    large = weak.max(1)
    mass = weak.sum(1)
    family = np.where(
        c <= 1,
        opposition[:, :2].sum(1),
        np.where((c == 5) | (c == 6), opposition[:, 5:7].sum(1), 0),
    )
    agree = s["vote"]
    affirm, conflict = terms(s)
    cost = (1 - f) * 0.40
    caution = 0.12 * conflict + 0.035 * (h["empty"] | h["preview"]) + cost
    std = s["spread"]
    ensure = s["eligible"] & (s["score"] >= 0.32)
    strictprice = ((c != 9) & (c != 10)) | (h["qask"] & ~conflict & ~h["tiny"] & ~h["preview"])
    risk = mass + 0.5 * large
    scores = dict(
        core=np.where(core, 1.0, -1.0),
        level=u,
        minimum=low,
        separation=0.5 + 0.5 * gap,
        stable=u - std,
        consensus=0.6 * u + 0.4 * agree,
        fit=u * f,
        evidence=np.where(safe | (u >= 0.85), u, -1.0),
        phase=np.where(phase, 1.0, -1.0),
        competing=u - 0.7 * large,
        protect=u - risk,
        family=u + 0.3 * family - mass,
        fragile=0.5 * u + 0.5 * (1 - mass),
        reserve=0.5 * (1 + u) - 0.75 * large - 0.25 * mass,
        support=u + 0.2 * family - 0.12 * conflict - 0.3 * mass + 0.05 * affirm - cost,
        affirm=u + 0.10 * affirm - caution,
        evidence_gap=0.75 * u + 0.25 * low + 0.1 * affirm - caution - 0.65 * large,
        robust=low - 0.7 * mass - cost,
        stage_gap=np.where(strictprice, 0.5 * u + 0.5 * low - 0.7 * mass - 0.1 * conflict, -1),
        rival_cap=np.where((large < 0.12) | ((c == 7) & (p2 < 0.25)), u, -1),
        reroute=np.where(strictprice & (~conflict | affirm), u - 0.3 * large - cost, -1),
    )
    if z is not None:
        yes, no = meaning(s, z)
        scores.update(
            meaning=u * 0.7 + yes * 0.3,
            conflict=u + 0.24 * (yes - no) - 0.6 * large - cost,
            semantic_safe=np.where((no < 0.60) | (yes >= 0.40), u - 0.5 * mass, -1),
            semantic_stage=u - 0.6 * large - 0.2 * no - caution + 0.20 * yes,
        )
    return {name: np.where(ensure, v, -1.0) for name, v in scores.items()}


def decide(s, core, scores, config):
    approve = np.zeros(len(core), bool)
    for c, option in config.items():
        ok = scores[option["rule"]] >= option["cut"]
        if option.get("keep", False):
            ok = ok | core
        if option.get("trim", False):
            ok = ok & core
        approve |= ok & (s["top"] == int(c)) & s["eligible"]
    return approve
