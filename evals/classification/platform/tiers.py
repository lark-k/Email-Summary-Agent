"""Rules for corroborated and ambiguous requests."""

import numpy as np

from .evidence import cues, evidence
from .prompts import QUESTIONS
from .risk import meaning


def language(s, raw):
    assert list(QUESTIONS) == [
        "response",
        "document",
        "lifecycle",
        "milestone",
        "info",
        "request",
    ]
    assert raw.shape == (len(s["top"]), 29)
    reply, doc, cycle, step, kind, ask = np.split(raw, [6, 10, 13, 18, 23], axis=1)
    assert all(np.allclose(x.sum(1), 1, atol=1.0e-3) for x in (reply, doc, cycle, step, kind, ask))
    c = s["top"]
    ii = np.arange(len(c))
    # Collapse the 12 offers for corroboration only. Their displayed probabilities remain
    # unmodified.
    tech = (reply[:, 0] + kind[:, 1] + ask[:, 3] + step[:, 3]) / 4
    quote = (reply[:, 1] + doc[:, 0] + step[:, 1] + ask[:, 0]) / 4
    order = (reply[:, 2] + doc[:, 1] + step[:, 2] + ask[:, 1]) / 4
    general = (reply[:, 3] + kind[:, 0] + ask[:, 2] + 0.5 * doc[:, 2] + 0.5 * step[:, 0]) / 4
    demo = (reply[:, 4] + kind[:, 2] + ask[:, 4]) / 3
    reject = (reply[:, 5] + ask[:, 5] + kind[:, 4]) / 3
    table = np.column_stack([tech, quote, order, general, demo, reject])
    key = np.array([0, 0, 0, 0, 0, 2, 2, 3, 5, 1, 1, 4])[c]
    yes = table[ii, key]
    other = table.copy()
    other[ii, key] = 0
    lead = other.max(1)
    uncertain = cycle[:, 2]
    old, new = cycle[:, 0], cycle[:, 1]
    sale = np.isin(c, [5, 6, 9, 10])
    contract = np.where(sale, np.where((c == 5) | (c == 9), old - new, new - old), 0)
    return dict(
        choice=yes,
        alternative=lead,
        other=other,
        deals=order + quote,
        quote=quote,
        invoice=order,
        info=general,
        demo=demo,
        tech=tech,
        none=reject,
        life=contract,
        unclear=uncertain,
        payment=doc[:, 1],
        bid=doc[:, 0],
    )


FRESH = [
    "literal",
    "acted",
    "plain_match",
    "check_action",
    "revision",
    "priority_stage",
    "sales_stage",
    "alert",
    "evaluate_answer",
    "extra_view",
    "pricing_alt",
    "guard_both",
    "counter_claim",
    "careful_majority",
    "intent_read",
    "clause_term",
    "action_signal",
    "concrete",
    "proof_check",
    "query_agree",
    "stages_join",
    "stronger",
    "weak_lower",
    "adjust_request",
]


def review(s, cols, z, raw):
    q = language(s, raw)
    h = s["flags"]
    c = s["top"]
    u = s["score"]
    r = np.arange(len(c))
    alt = s["p"].copy()
    alt[r, c] = 0
    yes = q["choice"]
    no = q["alternative"]
    tie = yes - no
    high = (yes >= 0.5) & (yes > no)
    low = (no > 0.55) & (no > yes)
    positive = (yes >= no) | (yes >= 0.4)
    life = q["life"]
    other = q["other"]
    against = other[:, 1] + other[:, 3] + other[:, 4]
    past, opposition = meaning(s, z)
    w = alt[:, 7] + 1.25 * alt[:, 10] + 0.6 * alt[:, 9] + 0.5 * alt[:, 11]
    high_alt = alt[:, [7, 9, 10, 11]].max(1)
    i = evidence(s, cols)
    ok = i["valid"]
    price = i["price"]
    bad = i["collision"]
    act = i["action"]
    warn = i["worry"]
    family = (c <= 1) * alt[:, :2].sum(1) + np.isin(c, [5, 6]) * alt[:, 5:7].sum(1)
    cost = 0.35 * s["spread"] + 0.45 * (1 - s["f"])
    quote = np.isin(c, [9, 10])
    invoice = np.isin(c, [5, 6])
    prior = np.where(quote, q["payment"] - q["bid"], np.where(invoice, q["bid"] - q["payment"], 0))
    ready = ~quote | (h["qask"] & ~(h["fault"] | h["decline"] | h["ifile"] | h["iask"]))
    vested = ((yes + past) > (no + opposition)) & ~bad
    big = u + 0.13 * act - 0.15 * warn - 0.20 * price + 0.20 * tie - 0.45 * w - cost
    out = dict(
        literal=np.where(positive, u, -1),
        acted=np.where(positive & ok, u, -1),
        plain_match=np.where(ok & ~(bad & low), u, -1),
        check_action=np.where(ok & (high | act), u - 0.5 * w, -1),
        revision=0.7 * u + 0.30 * yes - cost,
        priority_stage=u + 0.20 * tie - 0.20 * prior + 0.08 * life - 0.3 * w - 0.11 * warn,
        sales_stage=np.where(
            ready, u - 0.3 * prior - 0.1 * against + 0.15 * life - 0.6 * w - cost, -1
        ),
        alert=np.where(ok, u + 0.15 * act - 0.23 * low - 0.2 * bad - 0.65 * w, -1),
        evaluate_answer=u - 0.4 * no + 0.15 * yes - 0.8 * w + 0.15 * family,
        extra_view=0.8 * u + 0.2 * yes - 0.15 * no - 0.5 * high_alt + 0.1 * act - cost,
        pricing_alt=np.where(
            ok & ~((life < -0.4) & bad),
            u + 0.2 * tie - 0.17 * price - 0.12 * bad + 0.1 * life - 0.6 * w,
            -1,
        ),
        guard_both=np.where(ok & ((~low & ~bad) | high), u + 0.1 * act - 0.5 * w, -1),
        counter_claim=np.where(
            ok,
            u - 0.5 * against + 0.18 * yes - 0.12 * no - 0.25 * high_alt - 0.25 * warn,
            -1,
        ),
        careful_majority=np.where(vested & ok, u, -1),
        intent_read=np.where(ok, big, -1),
        clause_term=np.where(
            ok,
            u + 0.15 * life - 0.25 * prior - 0.12 * warn - 0.15 * price + 0.10 * act - 0.9 * w,
            -1,
        ),
        action_signal=u - 0.22 * against + 0.18 * act - 0.15 * warn + 0.2 * tie - cost - 0.7 * w,
        concrete=u + 0.3 * high - 0.25 * low - 0.25 * bad - 0.55 * w - cost,
        proof_check=np.where(ok & (act | ~low), u - 0.25 * bad - 0.6 * w + 0.12 * life, -1),
        query_agree=np.where(
            ready & ~(bad & (no > yes)), u + 0.12 * act - 0.4 * w + 0.24 * tie, -1
        ),
        stages_join=np.where(
            ok,
            u + 0.15 * (past - opposition) + 0.18 * tie - 0.9 * w + 0.1 * act - cost,
            -1,
        ),
        stronger=np.where(
            ready,
            u + 0.3 * family + 0.20 * tie - 0.35 * against - 0.7 * w - 0.15 * warn,
            -1,
        ),
        weak_lower=np.where(
            ready, u - 1.45 * w + 0.18 * life - 0.13 * bad - 0.15 * no + 0.10 * act, -1
        ),
        adjust_request=np.where(
            ready,
            u - 0.2 * price - 0.2 * bad + 0.12 * act + 0.25 * tie + 0.1 * family - 0.6 * w - cost,
            -1,
        ),
    )
    assert list(out) == FRESH
    return {k: np.where(s["eligible"] & (u >= 0.35), v, -1.0) for k, v in out.items()}


CUE = [
    "stated",
    "congruent",
    "addressed",
    "talk",
    "second",
    "protected",
    "prices",
    "immediate",
    "priority",
    "document",
    "unopposed",
    "implicit",
    "seller",
    "distinct",
    "questions",
    "confident",
]


LANG = [
    "agreement",
    "natural",
    "aligned",
    "endorsed",
    "accepted",
    "talk_lang",
    "verify_lang",
    "match_lang",
]


FURTHER = [
    "prompt",
    "prompt_veto",
    "prompt_ok",
    "prompt_strong",
    "prompt_bool",
    "prompt_money",
]


PENALTIES = [0.2, 0.4, 1.0]


def names(sigs, levels=PENALTIES):
    return [f"tier_{k}_{int(v * 100)}" for k in sigs for v in levels]


def predicates(s, cols, z=None, new=None):
    h = s["flags"]
    c = s["top"]
    p = s["p"]
    alt = p.copy()
    alt[np.arange(len(c)), c] = 0
    e = cues(s)
    v = evidence(s, cols)
    pool = alt[:, [7, 9, 10, 11]]
    big = pool.max(1)
    weak = pool.sum(1)
    hard = alt[:, 7] + alt[:, 10]
    no = h["empty"] | h["preview"]
    flags = ~(h["pay"] | h["iask"] | h["ifile"] | h["fault"] | h["askdemo"] | h["decline"])
    quote = (c == 9) | (c == 10)
    ok = v["valid"]
    yes = v["confirmed"]
    worry = v["worry"]
    stages = (~quote | (h["qask"] & flags)) & ((c != 11) | h["demo"])
    action = v["action"]
    multi = v["collision"]
    keys = dict(
        stated=e["positive"] & ~e["mismatch"],
        congruent=~e["conflict"] & e["consistent"],
        addressed=ok & ~multi,
        talk=stages & ~no & ((hard < 0.075) | action) & ~v["price"],
        second=stages & (big < 0.1),
        protected=stages & ((weak < 0.12) | e["positive"]) & ~v["other"],
        prices=ok & ~v["price"] & ~v["shift"],
        immediate=action & ~worry,
        priority=ok & ~v["other"] & (yes | (hard < 0.08)),
        document=stages
        & (v["case"] | (~quote & ((c < 5) | (c > 6))))
        & ~(v["price"] | v["change"]),
        unopposed=ok & ~worry,
        implicit=ok & ~(e["mismatch"] | v["price"] | v["shift"]),
        seller=ok & ~v["other"],
        distinct=~multi & (s["vote"] >= 0.90) & (hard < 0.12),
        questions=stages & (yes | ~multi) & ~(v["question"] & (c != 7)),
        confident=~multi & (v["action"] | e["main"]) & ~no,
    )
    assert list(keys) == CUE
    if z is not None:
        live, rival = meaning(s, z)
        keys.update(
            agreement=ok & (live > rival),
            natural=ok & ((live >= 0.4) | (rival <= 0.55)) & ~multi,
            aligned=ok & ((live >= 0.4) | (rival <= 0.55)),
            endorsed=stages & (live > 0.50) & (live > rival),
            accepted=ok & (action | ((rival <= 0.4) & ~multi)),
            talk_lang=ok & (live > rival) & (hard < 0.16) & ~v["price"],
            verify_lang=ok & ((live > rival) & ~worry | action) & ~multi,
            match_lang=stages & (rival < 0.6) & (weak < 0.15),
        )
    if new is not None:
        ans = language(s, new)
        live = ans["choice"]
        rival = ans["alternative"]
        money = ans["deals"]
        keys.update(
            prompt=ok & (live > rival),
            prompt_veto=ok & ((live > 0.35) | (rival < 0.50)),
            prompt_ok=ok & ~multi & (live >= rival),
            prompt_strong=ok & (live > 0.5) & (live >= rival),
            prompt_bool=ok & ((live > rival) & ~worry | action),
            prompt_money=ok & ((money > 0.55) == (quote | (c == 5) | (c == 6))),
        )
    return keys


def dual(s, columns, z=None, new=None):
    tests = predicates(s, columns, z, new)
    score = s["score"]
    return {
        name: np.where(s["eligible"] & (score >= 0.35), score - p * (~mask), -1)
        for key, mask in tests.items()
        for p in PENALTIES
        for name in names([key], [p])
    }
