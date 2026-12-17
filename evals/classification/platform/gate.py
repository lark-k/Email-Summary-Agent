"""Model consensus, action evidence and review eligibility."""

import numpy as np

from .settings import ACTIVE, CFG, FLAGS, order


def check(proposed, flags):
    a = {key: v.astype(bool) for key, v in zip(FLAGS, flags.T, strict=True)}
    q = np.isin(proposed, [9, 10])
    bill = np.isin(proposed, [5, 6])
    named = proposed != 12
    renewal = proposed == 9
    new = proposed == 10
    show = proposed == 11
    ask = a["qask"]
    about_price = ask | a["discount"]
    confirmed = a["iask"] | a["pay"] | a["commit"]
    # A document title and the action currently sought may differ.
    cross = (q & (confirmed | a["decline"] | a["ifile"])) | (
        bill & (about_price | a["decline"]) & ~(confirmed | a["ifile"])
    )
    # A quotation without an explicit request or a clear lifecycle is difficult to route.
    extra = q & (~ask | (renewal & ~a["ext"]) | (new & a["ext"] & ~a["more"]))
    stage = q & (a["short"] & ~a["more"])
    weak_invoice = bill & ~(confirmed | a["it"] | a["ifile"])
    conflict = (bill | q) & (a["fault"] | a["askdemo"])
    meetup = show & (~a["demo"] | a["mixed"] | a["fault"])
    minimal = (bill | q | show) & (a["tiny"] | a["preview"] | a["empty"])
    question = (proposed == 7) & (a["fault"] | a["askdemo"] | confirmed)
    all_flags = dict(
        cross=cross,
        quote=extra,
        short_quote=stage,
        invoice=weak_invoice,
        multiple=conflict,
        meeting=meetup,
        brief=minimal,
        other=question,
        absent=a["empty"] & named,
    )
    return all_flags


GUARDS = {
    "none": [],
    "cross": ["cross"],
    "document": ["cross", "quote", "invoice"],
    "stage": ["cross", "quote", "short_quote"],
    "sales": ["cross", "quote", "short_quote", "invoice"],
    "sales_meeting": [
        "cross",
        "quote",
        "short_quote",
        "invoice",
        "multiple",
        "meeting",
    ],
    "evidence": [
        "cross",
        "quote",
        "short_quote",
        "invoice",
        "multiple",
        "meeting",
        "brief",
        "other",
        "absent",
    ],
    "general": ["cross", "multiple", "meeting", "brief", "other", "absent"],
}


def pass_check(name, flags):
    keys = GUARDS[name]
    return ~np.logical_or.reduce([flags[k] for k in keys]) if keys else np.ones_like(flags["cross"])


def make_thresholds(other, invoice, inquiry, quotation, demo):
    t = np.full(12, 1.01)
    t[ACTIVE] = [other, other, invoice, invoice, inquiry, quotation, quotation, demo]
    return t


def facts(flag):
    return {k: t.astype(bool) for k, t in zip(FLAGS, flag.T, strict=True)}


def rules(f, p, flags, spread, agree, spec):
    rank = order(p)[:, 0]
    safe = pass_check("evidence", check(rank, flags))
    valid = (f >= 0.7) & np.isin(rank, ACTIVE)
    params = spec[:5]
    z, kind = spec[-2:]
    one = p.max(1)
    limit = make_thresholds(*params)[rank]
    margin = one - z * spread
    strong = margin >= 0.85
    ok = valid & (strong | (safe & (margin >= limit)))
    if kind == "agree":
        return ok & (agree >= 0.95)
    if kind == "bound":
        return ok
    a = facts(flags)
    quote = np.isin(rank, [9, 10])
    bill = np.isin(rank, [5, 6])
    commercial = a["qask"] | a["qfile"] | a["qt"] | a["discount"]
    evidence = a["qask"] | (a["qt"] & (a["qfile"] | a["discount"]))
    ready = a["pay"] | a["iask"] | a["commit"] | a["ifile"]
    conflict = a["iask"] | a["pay"] | a["decline"] | a["ifile"] | a["askdemo"] | a["fault"]
    life = ((rank == 9) & a["ext"]) | ((rank == 10) & (~a["ext"] | a["more"]))
    isquote = valid & quote & life & (margin >= limit) & evidence & ~conflict & ~a["empty"]
    if kind == "action":
        return np.where(quote, isquote, ok)
    if kind == "stage":
        # Explicit requests can be followed up when confident. Orders that already
        # reached payment and short ambiguous replies should stay in review.
        confirmed = (
            valid
            & quote
            & life
            & (margin >= limit)
            & a["qask"]
            & ~conflict
            & ~(a["tiny"] | a["preview"])
        )
        return np.where(quote, confirmed, ok)
    assert kind in ("both", "document")
    billgood = (
        valid
        & bill
        & (margin >= limit)
        & (ready | a["it"])
        & ~(a["decline"] | a["askdemo"] | a["fault"] | a["empty"])
        & ~(commercial & ~ready)
    )
    if kind == "both":
        billgood &= ~a["preview"] & ~a["tiny"] & ~(a["qask"] & ~a["iask"])
    return np.where(quote, isquote, np.where(bill, billgood, ok))


def support(data):
    p = data["p"]
    leader = order(p.mean(0))[:, 0]
    strength = p[:, np.arange(len(leader)), leader]
    agree = (p.argmax(2) == leader[None, :]).mean(0)
    return strength.std(0), agree


def compare():
    return {"stage": [0.70, 0.85, 0.65, 0.65, 0.75, 0, "stage"]}


def decide(data, flag):
    return rules(data["fit"].mean(0), data["p"].mean(0), flag, *support(data), compare()["stage"])


def vote(data, fl, n=4):
    assert len(data["p"]) % n == 0
    top = order(data["p"].mean(0))[:, 0]
    full = decide(data, fl)
    if n == 1:
        return full, full.astype(int)
    votes = []
    for sl in np.split(np.arange(len(data["p"])), n):
        sub = {k: data[k][sl] for k in ("p", "fit")}
        agree = order(sub["p"].mean(0))[:, 0] == top
        votes.append(agree & decide(sub, fl))
    count = np.sum(votes, axis=0)
    return full & (count == n), count


def profile(data, external_flags):
    f, p = data["fit"].mean(0), data["p"].mean(0)
    rank = order(p)
    c = rank[:, 0]
    i = np.arange(len(f))
    val = data["p"][:, i, c]
    prec = np.take_along_axis(p, rank[:, :3], axis=1)
    mean, second, third = prec.T
    eligible = (f >= CFG["business_threshold"]) & np.isin(c, ACTIVE)
    assert np.allclose(p.sum(1), 1) and np.allclose(val.mean(0), mean)
    flags = (np.asarray(external_flags)).astype(bool)
    assert flags.shape == (len(f), len(FLAGS))
    return dict(
        f=f,
        p=p,
        rank=rank,
        top=c,
        eligible=eligible,
        score=mean,
        two=second,
        three=third,
        gap=mean - second,
        lower=val.min(0),
        spread=val.std(0),
        vote=(data["p"].argmax(2) == c).mean(0),
        fmin=data["fit"].min(0),
        fsd=data["fit"].std(0),
        flags=dict(zip(FLAGS, flags.T, strict=True)),
    )
