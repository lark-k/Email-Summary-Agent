"""Votes used by the selected evidence rules."""

import numpy as np

from .evidence import cues, evidence
from .markers import LABELS
from .risk import decide
from .settings import ACTIVE


def spec(sequence):
    pairs = sequence.split()
    assert len(pairs) == 8
    out = {}
    for c, pair in zip(ACTIVE, pairs, strict=True):
        key, cut = pair.split("=")
        opt = dict(rule=key.lstrip("+"), cut=float(cut))
        if key[0] == "+":
            opt["keep"] = True
        out[str(c)] = opt
    return out


TEXT = spec(
    "family=.65 competing=.40 support=.60 family=.65 direct=.70 "
    "tier_addressed_40=.35 reader=.35 explicit=.35"
)


MATCH = spec(
    "tier_talk_20=.45 competing=.40 support=.60 family=.65 semantic_evidence=.65 "
    "tier_addressed_40=.35 reader=.35 tier_aligned_40=.40"
)


INTENT = spec(
    "+screen_request=.50 competing=.40 pairwise=.65 tier_verify_lang_20=.50 "
    "semantic_evidence=.70 tier_addressed_40=.35 price_risk=.35 +semantic_safe=.35"
)


PROTECT = spec(
    "family=.55 competing=.40 support=.60 family=.65 semantic_evidence=.65 "
    "verify=.35 +reader=.35 +semantic_safe=.35"
)


CONFIRM = spec(
    "tier_second_40=.50 competing=.40 pairwise=.65 tier_distinct_40=.45 "
    "direct=.70 tier_addressed_40=.35 price_risk=.35 screen_request=.40"
)


FIRM = spec(
    "family=.55 competing=.40 support=.60 family=.65 semantic_evidence=.65 "
    "cross_sale=.35 phase_match=.35 explicit=.35"
)


CHARGE = spec(
    "tier_talk_20=.45 competing=.40 support=.60 stage_doc=.35 "
    "semantic_evidence=.65 tier_addressed_40=.35 price_risk=.35 tier_aligned_40=.40"
)


BASE = dict(
    text=TEXT,
    match=MATCH,
    intent=INTENT,
    protect=PROTECT,
    confirm=CONFIRM,
    firm=FIRM,
    charge=CHARGE,
)
VOTES = [
    "broad",
    "blend",
    "team",
    "cautious",
    "gate_adjusted",
    "ballot",
    "corroborate",
    "safeguards",
    "voters",
    "close_track",
]


DOCS = [
    "explicit_billing",
    "settled",
    "strong_title",
    "legitimate",
    "paid",
    "verify_order",
    "receipt_cross",
    "guard_info",
    "use_change",
    "protect_info",
    "credit",
    "charge_match",
    "status",
    "fresh_topic",
    "combine_ask",
]


def corroborate(s, a, r, x):
    decisions = {k: decide(s, a, r, v) for k, v in BASE.items()}

    def pct(keys):
        return np.mean([decisions[k] for k in keys.split()], axis=0)

    all_votes = pct("text match intent protect confirm")
    small = pct("match protect intent firm charge")
    group = pct("text match intent protect confirm firm charge")
    approve = pct("text protect confirm")
    c = s["top"]
    u = s["score"]
    p = s["p"]
    n = len(p)
    alt = p.copy()
    alt[np.arange(n), c] = 0
    risk = alt[:, 7] + alt[:, 10] + 0.5 * alt[:, 9] + 0.5 * alt[:, 11]
    opp = alt[:, [7, 9, 10, 11]].max(1)
    weak = alt[:, [7, 9, 10, 11]].sum(1)
    i = evidence(s, x)
    results = dict(
        broad=all_votes,
        blend=small,
        team=group,
        cautious=approve,
        gate_adjusted=0.50 * group + 0.50 * u,
        ballot=0.5 * small + 0.5 * all_votes,
        corroborate=0.32 * approve + 0.68 * u - 0.35 * risk,
        safeguards=0.65 * u + 0.35 * group - 0.4 * weak - 0.1 * i["worry"] + 0.1 * i["action"],
        voters=0.6 * u + 0.4 * all_votes - 0.4 * opp,
        close_track=0.65 * group + 0.35 * s["vote"] - 0.2 * weak,
    )
    assert list(results) == VOTES
    return {k: np.where(s["eligible"] & (u >= 0.35), v, -1) for k, v in results.items()}


def documents(s, x):

    h = s["flags"]
    c = s["top"]
    u = s["score"]
    p = s["p"]
    n = len(p)
    alt = p.copy()
    alt[np.arange(n), c] = 0
    risk = alt[:, 7] + alt[:, 10] + 0.5 * alt[:, 9] + 0.5 * alt[:, 11]
    weak = alt[:, [7, 9, 10, 11]].sum(1)
    i = evidence(s, x)
    e = cues(s)
    a = dict(zip(LABELS, x.T, strict=True))
    invoice = (c == 5) | (c == 6)
    quote = (c == 9) | (c == 10)
    info = c == 7
    payment = h["pay"] | h["iask"] | h["commit"] | a["pofile"]
    confirming = payment | a["body_invoice"] | h["ifile"]
    proof = confirming | h["it"]
    current = payment | a["want_invoice"] | a["pofile"]
    trouble = h["askdemo"] | h["fault"] | h["decline"] | i["teaching"]
    status = a["body_change"] | a["body_extra"] | a["body_confirm"]
    stage = a["body_renew"] | h["ext"]
    title = a["topic_invoice"] | a["topic_renew"]
    lifecycle = np.where((c == 5) | (c == 9), stage & ~a["body_extra"], ~stage | a["body_extra"])
    debate = trouble | i["shift"] | (a["body_quote"] & ~confirming) | a["want_price"]
    questions = (a["body_general"] | a["body_confirm"]) & ~(
        a["body_money"] | a["want_invoice"] | a["body_order"]
    )
    firm = np.where(
        invoice,
        confirming & ~debate,
        np.where(
            quote,
            h["qask"] & ~confirming & ~trouble,
            np.where(info, i["question"] & ~i["upfront"], e["main"]),
        ),
    )
    good = i["valid"] & (~invoice | proof & ~debate)
    amount = alt[:, 5:7].sum(1) * invoice
    alert = (
        invoice & (debate | ~lifecycle | questions)
        | (info & (i["upfront"] | i["meet"]))
        | (quote & ~firm)
    )
    cost = 0.40 * s["spread"] + 0.50 * (1 - s["f"])
    stage_ok = np.where(
        invoice, ~(debate | questions | status & ~confirming), i["valid"] & ~i["other"]
    )
    cfg = dict(
        explicit_billing=np.where(firm, u, -1),
        settled=np.where(good, u + 0.13 * current - 0.6 * weak - 0.12 * ~lifecycle, -1),
        strong_title=np.where(
            good,
            u - 0.2 * status - 0.7 * weak + 0.16 * title - 0.2 * questions - cost,
            -1,
        ),
        legitimate=np.where(stage_ok, u + 0.12 * firm - 0.9 * risk - cost, -1),
        paid=np.where(~invoice | payment, u - 0.45 * weak - 0.15 * alert + 0.15 * firm - cost, -1),
        verify_order=np.where(
            ~invoice | proof,
            u - 0.22 * alert - 0.5 * weak + 0.14 * firm - 0.16 * ~lifecycle,
            -1,
        ),
        receipt_cross=u
        + 0.14 * firm
        - 0.3 * alert
        - 0.5 * risk
        + 0.15 * amount
        - 0.12 * status
        - cost,
        guard_info=np.where(stage_ok, u - 0.45 * risk - 0.25 * alert + 0.15 * amount, -1),
        use_change=np.where(
            i["valid"],
            u - 0.18 * alert - 0.2 * status - 0.13 * ~lifecycle + 0.05 * firm - 0.8 * risk,
            -1,
        ),
        protect_info=np.where(
            ~(i["question"] & ~info) & i["valid"],
            u + 0.10 * firm - 0.6 * risk - 0.20 * i["price"] - cost,
            -1,
        ),
        credit=np.where(
            good & ~(invoice & ~lifecycle),
            u + 0.16 * firm - 0.35 * weak - 0.1 * alert,
            -1,
        ),
        charge_match=np.where(
            i["valid"],
            u + 0.15 * firm - 0.3 * debate - 0.25 * ~lifecycle - 0.65 * weak - cost,
            -1,
        ),
        status=np.where(~invoice | stage_ok & lifecycle, u, -1),
        fresh_topic=np.where(
            i["valid"] & ~(invoice & (trouble | questions | ~lifecycle)),
            u - 0.6 * weak + 0.15 * firm,
            -1,
        ),
        combine_ask=np.where(
            good, u + 0.25 * firm - 0.2 * alert - 0.8 * risk - 0.12 * status - cost, -1
        ),
    )
    assert list(cfg) == DOCS
    return {k: np.where(s["eligible"] & (u >= 0.35), v, -1) for k, v in cfg.items()}
