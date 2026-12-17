"""Separate literal, semantic, transaction and stage evidence."""

import numpy as np

from .markers import LABELS
from .risk import bank, meaning, terms

RULES = [
    "veto",
    "strong",
    "explicit",
    "direct",
    "phase_match",
    "caution",
    "joint",
    "cross_sale",
    "tentative",
    "accountable",
    "lower_bound",
    "support_safe",
    "second_sales",
    "crowded",
    "plural",
    "adjacent",
    "weighted",
    "pairwise",
]


SEM = [
    "semantic_confirm",
    "semantic_veto",
    "semantic_evidence",
    "stage_both",
    "laya_action",
    "laya_consensus",
    "laya_rank",
]


def cues(s):
    h = s["flags"]
    c = s["top"]
    te = c < 2
    inv = (c == 5) | (c == 6)
    quote = (c == 9) | (c == 10)
    demo = c == 11
    info = c == 7
    renew = (c == 9) | (c == 5)
    order = h["commit"] | h["iask"] | h["pay"] | h["ifile"]
    payment = h["pay"] | h["iask"] | h["ifile"]
    general = (h["question"] | h["decline"]) & ~(h["qask"] | h["askdemo"] | payment | h["fault"])
    price = h["qask"] | h["discount"] | h["qfile"] | (h["price"] & ~order)
    sign = h["askdemo"] | (h["demo"] & h["book"])
    unknown = h["preview"] | h["empty"]
    valid = np.where(renew, h["ext"], ~h["ext"] | h["more"])
    main, conflict = terms(s)
    positive = (
        (te & h["fault"])
        | (inv & order & valid)
        | (quote & h["qask"] & valid & ~payment)
        | (demo & sign)
        | (info & general)
    )
    mismatch = (
        (te & (h["decline"] | sign | general | price | payment))
        | (inv & ((price & ~order) | h["decline"] | sign | h["fault"] | general))
        | (quote & (~h["qask"] | payment | h["decline"] | h["fault"] | sign))
        | (info & (h["fault"] | sign | payment | h["trial"] | h["qask"]))
        | (demo & (~h["demo"] | h["fault"] | h["qask"] | payment))
    )
    consistent = (
        ~quote | (h["qask"] & valid & ~payment & ~h["decline"] & ~sign & ~h["fault"] & ~unknown)
    ) & (~demo | (h["demo"] & ~h["fault"] & ~h["qask"]))
    prior = np.zeros_like(s["p"])
    prior[:, :2] = h["fault"][:, None] * 0.12
    prior[:, 5] = order * h["ext"] * 0.16
    prior[:, 6] = order * (~h["ext"] | h["more"]) * 0.16
    prior[:, 7] = general * 0.14 + h["decline"] * 0.12
    prior[:, 9] = (h["qask"] | price & ~order) * h["ext"] * 0.16
    prior[:, 10] = (h["qask"] | price & ~order) * (~h["ext"] | h["more"]) * 0.18
    prior[:, 11] = sign * 0.2
    return dict(
        main=main,
        conflict=conflict,
        positive=positive,
        mismatch=mismatch,
        consistent=consistent,
        prior=prior,
        price=price,
        order=order,
        unknown=unknown & ~main,
        valid=valid,
    )


def more(s, d, core, z=None):
    p = s["p"]
    u = s["score"]
    c = s["top"]
    r = np.arange(len(c))
    f = s["f"]
    h = s["flags"]
    extra = cues(s)
    agree = extra["positive"]
    refuse = extra["mismatch"]
    ok = extra["consistent"]
    alt = p.copy()
    alt[r, c] = 0
    # Difficulty due to alternatives, with higher cost for confusing inquiry and quote requests.
    consult = alt[:, 7]
    new = alt[:, 10]
    ext = alt[:, 9]
    show = alt[:, 11]
    family = alt[:, [0, 1]].sum(1) * np.isin(c, [0, 1]) + alt[:, [5, 6]].sum(1) * np.isin(c, [5, 6])
    high = np.maximum(consult, new)
    group = consult + new
    other = group + ext + show
    sensitive = group + 0.50 * (ext + show)
    danger = np.maximum(alt, extra["prior"])
    danger[r, c] = 0
    counter = danger[:, [7, 9, 10, 11]].sum(1)
    std = s["spread"]
    gap = s["gap"]
    payment = extra["order"]
    doubt = refuse * 0.18 + 0.1 * extra["unknown"]
    cost = 0.55 * (1 - f)
    discount = 0.45 * std + cost
    guard = ok & ~extra["unknown"]
    indicated = np.where(
        (c == 9) | (c == 10),
        extra["valid"] & h["qask"] & ~(h["iask"] | h["ifile"] | h["decline"]),
        True,
    )
    amount = alt[:, 6] + alt[:, 5]
    ordered = (c == 5) | (c == 6)
    mismatch = ordered & (extra["price"] & ~payment | (~extra["valid"] & h["ext"]))
    certainty = u + 0.12 * agree - doubt - cost
    # Shared weights and fixed baselines. Every rule is the same function for all input cases.
    value = dict(
        veto=np.where(~refuse & ok, u, -1),
        strong=np.where((~refuse & ok) | (u >= 0.90), u, -1),
        explicit=np.where(agree & ~refuse, u, -1),
        direct=np.where(guard, certainty, -1),
        phase_match=np.where(
            indicated,
            u + 0.20 * agree - 0.12 * refuse - 0.10 * mismatch - 0.6 * sensitive - cost,
            -1,
        ),
        caution=np.where(ok, certainty - 1.3 * sensitive, -1),
        joint=np.where(ok, u - 0.8 * counter - 0.20 * amount + 0.12 * agree - discount, -1),
        cross_sale=np.where(
            indicated,
            u
            - 0.7 * new
            - 0.8 * consult
            - 0.35 * ext
            - 0.2 * show
            - 0.13 * mismatch
            - 0.2 * extra["conflict"]
            + 0.15 * extra["main"],
            -1,
        ),
        tentative=u - 1.25 * counter - 0.4 * danger.max(1) - cost + 0.18 * agree,
        accountable=u + 0.22 * agree - 0.30 * refuse - 0.50 * danger.max(1) - discount,
        lower_bound=u - std - 1.25 * group - 0.45 * (ext + show) - cost,
        support_safe=u
        - 1.8 * high
        + 0.38 * family
        - 0.20 * extra["price"]
        - 0.5 * (ext + show)
        - 0.15 * refuse,
        second_sales=np.where(
            extra["price"] & ~np.isin(c, [9, 10]) & ~payment,
            -1,
            u - 0.7 * sensitive - 0.20 * refuse + 0.18 * agree,
        ),
        crowded=np.where(
            (sensitive < 0.15) | (agree & ~refuse),
            u - 0.45 * other - 0.15 * refuse - discount,
            -1,
        ),
        plural=u + 0.2 * family - 1.6 * group - 0.10 * refuse + 0.1 * agree - discount,
        adjacent=u
        - 2 * group
        - 0.25 * ext
        - 0.16 * mismatch
        - 0.22 * refuse
        + 0.08 * extra["main"],
        weighted=0.65 * u + 0.35 * (1 - 2 * sensitive) + 0.15 * agree - doubt - 0.3 * amount - cost,
        pairwise=np.where(
            guard, 0.80 + 0.2 * gap - 1.2 * high - 0.6 * other - 0.1 * refuse - cost, -1
        ),
    )
    if z is not None:
        yes, no = meaning(s, z)
        strong = (yes >= 0.55) & (yes > no)
        unsure = (no >= 0.5) & (no > yes)
        value.update(
            semantic_confirm=np.where(strong | (agree & ~unsure), u, -1),
            semantic_veto=np.where(ok & ~(unsure & refuse), u - 0.2 * refuse - 0.8 * group, -1),
            semantic_evidence=np.where(
                ok,
                u - 0.9 * group + 0.16 * agree - 0.13 * refuse + 0.22 * (yes - no) - discount,
                -1,
            ),
            stage_both=np.where(
                ok & (extra["main"] | strong),
                u - 0.6 * other - 0.25 * refuse - 0.1 * unsure,
                -1,
            ),
            laya_action=0.65 * u + 0.35 * yes - 0.6 * group + 0.13 * agree - 0.06 * refuse - cost,
            laya_consensus=u
            - 0.3 * no
            - 0.75 * sensitive
            + 0.15 * strong
            + 0.12 * agree
            - 0.15 * refuse,
            laya_rank=u - 0.7 * high - 0.15 * no - 0.25 * unsure + 0.12 * agree - 0.15 * refuse,
        )
    ensure = s["eligible"] & (u >= 0.35)
    assert set(value) == set(RULES + (SEM if z is not None else []))
    return {name: np.where(ensure, v, -1.0) for name, v in value.items()}


def total(s, d, core, z=None):
    return {**bank(s, d, core, z), **more(s, d, core, z)}


def specialist(s, z=None):
    p = s["p"]
    u = s["score"]
    c = s["top"]
    alt = p.copy()
    alt[np.arange(len(c)), c] = 0
    a = s["flags"]
    e = cues(s)
    risky = e["mismatch"]
    order = e["order"]
    price = e["price"]
    info = a["question"] | a["decline"]
    unclear = a["preview"] | a["empty"]
    ready = a["pay"] | a["ifile"] | a["iask"]
    quote = a["qask"] & ~ready & ~(a["askdemo"] | a["fault"] | a["decline"])
    demo = a["demo"] & ~(a["qask"] | a["fault"] | ready)
    inquiry = ~(a["fault"] | a["askdemo"] | a["iask"] | a["qask"] | a["trial"])
    missing = 1 - s["f"]
    soft = s["spread"] + 0.6 * missing
    talk = alt[:, 7]
    new = alt[:, 10]
    other = alt[:, 9]
    meet = alt[:, 11]
    weak = talk + new + other + meet
    family = alt[:, :2].sum(1) * (c <= 1) + alt[:, 5:7].sum(1) * np.isin(c, [5, 6])
    big = alt[:, [7, 9, 10, 11]].max(1)
    watch = 1.5 * talk + 1.8 * new + 0.6 * other + 0.5 * meet
    tech = c <= 1
    inv = (c == 5) | (c == 6)
    bidding = (c == 9) | (c == 10)
    veto = a["askdemo"] | a["decline"] | a["fault"]
    confirmed = np.select(
        [tech, inv, c == 7, bidding, c == 11],
        [a["fault"], order & ~veto, info & inquiry, quote, demo & a["askdemo"]],
        default=False,
    )
    context = np.select(
        [tech, inv, c == 7, bidding, c == 11],
        [
            ~(price | ready | a["askdemo"]),
            ~veto & (~price | order),
            inquiry,
            quote,
            demo,
        ],
        default=False,
    )
    action = np.where(context, u + 0.10 * confirmed - 0.50 * missing, -1.0)
    eligibility = (~bidding | quote) & ((c != 11) | demo)

    def screen(v):
        return np.where(eligibility, v, -1.0)

    warn = ~context | (bidding & ~e["valid"]) | unclear
    family_conflict = inv & (a["qask"] | a["fault"] | a["decline"] | a["askdemo"] | (info & ~order))
    close = u + 0.2 * family - 0.6 * weak - 0.12 * risky - 0.20 * missing
    base = np.select(
        [tech, inv, c == 7, bidding, c == 11],
        [
            u + 0.33 * family - watch - 0.2 * (price | ready) - 0.2 * (info & ~a["fault"]),
            u - 0.85 * weak - 0.18 * family_conflict - 0.12 * price + 0.13 * order,
            u + 0.15 * (info & inquiry) - 0.23 * ~inquiry - 0.16 * order,
            u + 0.18 * quote - 0.3 * ~quote - 0.1 * ~e["valid"],
            u + 0.1 * demo + 0.15 * a["askdemo"] - 0.25 * a["mixed"],
        ],
        default=-1.0,
    )
    values = dict(
        context=action,
        border=np.where(context, u - 0.65 * weak + 0.20 * family - 0.45 * soft, -1),
        action_first=screen(base - 0.35 * soft),
        request=screen(
            u + 0.25 * confirmed - 0.25 * warn - 0.65 * weak - 0.15 * unclear - 0.5 * soft
        ),
        plain_actions=np.where(context, u - 0.3 * big + 0.12 * confirmed - 0.10 * unclear, -1),
        lifecycle=screen(close + 0.23 * confirmed - 0.15 * warn - 0.15 * family_conflict),
        uncertain_billing=screen(
            u
            - 0.9 * (new + talk)
            - 0.15 * family_conflict
            - 0.15 * warn
            - 0.6 * soft
            + 0.10 * confirmed
        ),
        lossaware=screen(0.48 * base + 0.52 * close - 0.35 * watch - 0.30 * soft),
    )
    if z is not None:
        yes, no = meaning(s, z)
        values["answers"] = screen(0.6 * base + 0.4 * close + 0.2 * (yes - no) - 0.4 * soft)
    ensure = s["eligible"] & (u >= 0.35)
    return {k: np.where(ensure, v, -1.0) for k, v in values.items()}


EARLY = [
    "reader",
    "stage_doc",
    "stages",
    "step_proof",
    "price_risk",
    "intention",
    "topic",
    "evidence_now",
    "weight",
    "roles",
    "verify",
    "question_detail",
    "confirmed_order",
    "plain_quote",
    "details_veto",
    "screen_request",
    "guarded_price",
]


SLOW = ["reading_lang", "reading_proof", "reading_cross"]


def evidence(s, columns):
    a = dict(zip(LABELS, columns.T, strict=True))
    b = {k[5:]: v for k, v in a.items() if k.startswith("body_")}
    t = {k[6:]: v for k, v in a.items() if k.startswith("topic_")}
    f = s["flags"]
    price = b["price"] | b["quote"] | t["price"] | t["quote"] | a["qfile"]
    request = a["want_price"] | a["want_quote"] | f["qask"] | b["price"] & b["please"]
    bill = b["money"] | b["invoice"] | a["ifile"] | a["pofile"] | f["iask"] | b["order"]
    committed = b["money"] | a["want_invoice"] | a["ifile"] | a["pofile"] | f["iask"] | b["order"]
    change = b["change"] | b["extra"]
    renew = b["renew"] | t["renew"]
    plus = b["extra"] | t["extra"]
    system = b["app"] | b["install"] | t["install"]
    solve = (b["fault"] | t["fault"] | a["supportfile"]) & (system | b["support"] | b["please"])
    access = (b["install"] | t["install"]) & (b["support"] | b["fault"])
    discuss = b["confirm"] | b["general"] | t["general"]
    cancel = b["decline"] | f["decline"]
    show = b["demo"] | t["demo"] | a["calendar"]
    teach = b["training"] | t["training"] | a["want_training"]
    meeting = show | teach | b["meet"] & b["interest"] | a["calendar"]
    buy = (
        (b["interest"] & (b["acquire"] | b["items"] | t["acquire"] | b["app"]))
        | plus
        | b["acquire"]
    )
    likely_price = request | (price & ~committed) | (buy & ~(bill | solve | renew))
    inquiry = (discuss & ~(committed | request | show | solve)) | cancel
    counter = (price | buy | meeting) & ~committed
    changing = (
        (t["invoice"] | t["quote"])
        & (discuss | solve | teach | change | cancel)
        & ~(b["quote"] | b["invoice"] | b["money"] | b["order"])
    )
    # A current action can carry more information than a stale title or a quoted document.
    c = s["top"]
    tech = c <= 1
    invoice = (c == 5) | (c == 6)
    quote = (c == 9) | (c == 10)
    info = c == 7
    demo = c == 11
    life = np.where((c == 9) | (c == 5), renew & ~plus, (~renew | plus))
    good_quote = f["qask"] & ~(f["iask"] | f["ifile"] | cancel | f["askdemo"] | f["fault"])
    sign = (
        (tech & (solve | access))
        | (invoice & bill & life)
        | (info & inquiry)
        | (quote & good_quote)
        | (demo & show)
    )
    worry = (
        (tech & (counter | cancel | (discuss & ~solve & ~access)))
        | (invoice & (cancel | solve | meeting | changing | (request & ~committed) | ~life))
        | (quote & (~request | b["money"] | cancel | teach | show | solve))
        | (info & (meeting | solve | bill | (price & buy) | plus) & ~cancel)
        | (demo & (~show | request | solve | bill))
    )
    collision = (
        (tech & ((likely_price & ~solve) | teach | show | cancel))
        | (invoice & ((likely_price & ~bill & ~t["invoice"]) | inquiry | changing | show | solve))
        | (quote & (~good_quote | teach | show))
        | (info & ((bill | solve | teach | show | plus | b["price"] & buy) & ~cancel))
        | (demo & (~show | request | solve))
    )
    other = (
        (tech & (inquiry | likely_price | meeting))
        | (invoice & ~bill & (likely_price | inquiry | meeting))
        | (quote & (committed | ~request | teach | show))
        | (info & (committed | solve | meeting | price) & ~cancel)
        | (demo & (buy & price | request | bill))
    )
    action = (
        (quote & good_quote)
        | (demo & show & ~request)
        | (invoice & ~request & bill)
        | (tech & solve)
        | (info & (inquiry | cancel) & ~show)
    )
    # Predictions for a named business must still pass the independent business match.
    valid = (~quote | good_quote) & (~demo | show) & (~info | ~(teach | f["askdemo"]))
    needs_price = (~quote & likely_price & ~(committed | solve | cancel)) | (invoice & request)
    return dict(
        confirmed=sign,
        worry=worry,
        collision=collision,
        other=other,
        action=action,
        valid=valid,
        shift=changing & ~info,
        price=needs_price,
        change=change & invoice,
        rawprice=likely_price,
        case=life,
        question=inquiry,
        commercial=counter,
        upfront=committed,
        teaching=teach,
        meet=meeting,
        buy=buy,
    )


def signals(s, columns, z=None):
    i = evidence(s, columns)
    c = s["top"]
    u = s["score"]
    alt = s["p"].copy()
    alt[np.arange(len(c)), c] = 0
    e = cues(s)
    many = alt[:, [7, 9, 10, 11]].sum(1)
    peak = alt[:, [7, 9, 10, 11]].max(1)
    q = alt[:, 10]
    a = alt[:, 7]
    r = alt[:, 9]
    cost = 0.5 * (1 - s["f"]) + 0.40 * s["spread"]
    penalty = a + 1.2 * q + 0.5 * r + 0.5 * alt[:, 11]
    concern = i["collision"]
    bid = i["price"]
    warn = i["worry"]
    action = i["action"]
    yes = i["confirmed"]
    inc = i["other"]
    valid = i["valid"]
    shift = i["shift"]
    family = alt[:, :2].sum(1) * (c <= 1) + alt[:, 5:7].sum(1) * np.isin(c, [5, 6])
    protect = ~(bid & ~yes) & ~shift & valid
    direct = np.where(valid, u - 0.2 * concern + 0.1 * action, -1)
    support = u + 0.12 * yes - 0.20 * warn + 0.15 * family - 0.8 * penalty - cost
    doc = u - 0.25 * concern - 0.1 * inc - 0.13 * bid + 0.18 * action
    stage = u - 0.2 * shift - 0.22 * bid - 0.13 * warn + 0.1 * yes
    moderate = 0.45 * cost + 0.5 * many
    values = dict(
        reader=np.where(~concern & valid, u, -1),
        stage_doc=doc - 0.75 * penalty,
        stages=np.where(valid, stage - moderate, -1),
        step_proof=np.where(protect, support, -1),
        price_risk=np.where(
            ~bid & valid,
            u + 0.15 * action - 0.5 * penalty - 0.2 * i["change"] - 0.6 * cost,
            -1,
        ),
        intention=np.where(valid, doc - cost, -1),
        topic=stage + 0.15 * family - 0.65 * many - cost,
        evidence_now=np.where(action & ~warn, u, -1),
        weight=support - 0.07 * inc,
        roles=direct - 0.2 * inc + 0.25 * family - 1.6 * (a + q),
        verify=np.where(~warn | action, u - 0.5 * peak - 0.2 * bid + 0.1 * yes - cost, -1),
        question_detail=np.where(valid, doc - 0.35 * many - 0.15 * shift - 0.45 * cost, -1),
        confirmed_order=np.where(~inc & valid, u + 0.1 * yes - 0.7 * penalty + 0.15 * family, -1),
        plain_quote=np.where(valid, u, -1),
        details_veto=np.where(~warn & valid, u, -1),
        screen_request=np.where(protect, u - 0.6 * penalty + 0.15 * yes - 0.35 * cost, -1),
        guarded_price=direct
        - 0.22 * bid
        - 0.1 * shift
        - 0.45 * many
        + 0.05 * e["main"]
        - 0.5 * cost,
    )
    if z is not None:
        prefer, refuse = meaning(s, z)
        values.update(
            reading_lang=direct + 0.26 * (prefer - refuse) - 0.65 * penalty - cost,
            reading_proof=np.where(
                valid, 0.8 * stage + 0.2 * prefer - 0.22 * refuse - 0.45 * many, -1
            ),
            reading_cross=np.where(
                ~concern | action,
                0.75 * u + 0.25 * prefer - 0.55 * penalty - 0.15 * bid - 0.3 * cost,
                -1,
            ),
        )
    ok = s["eligible"] & (u >= 0.35)
    assert list(values) == EARLY + (SLOW if z is not None else [])
    return {key: np.where(ok, x, -1) for key, x in values.items()}
