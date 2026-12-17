"""Sequence, reset and specialized decisions. Use only information available at prediction."""

import numpy as np

from . import review
from .settings import CFG
from .specialists import PAIRS, routes


def update_scores(initial, core, z, renew=0.0, trial=0.0):
    p = initial.copy()
    for k, shift in enumerate((renew, trial)):
        pair = PAIRS[k]
        p = routes(p, core, z[:, k], pair, shift, top2=True)
    return p


def recheck_activation(p, s, x, t):
    # A new error after delivery points in the opposite direction from a
    # new delivery after an earlier error. Do not undo a reset or renewal.
    q = p.copy()
    gap = s[:, 0] - s[:, 1:].max(1)
    settled = t["issue_then_additional"] | t["set_up_only"]
    key = (x["late_new_key_error"] & x["activation_error"]) | t["added_key_error"]
    q[(p == 0) & settled] = 4
    q[(p == 4) & key & ~x["reset_mentioned"] & ~settled & (gap > -1.25)] = 0
    return q


def recheck_trial(p, s, x, t):
    q = p.copy()
    gap = s[:, 2] - np.max(s[:, [0, 1, 3, 4]], axis=1)
    later = (
        t["trial_to_purchase"] | t["trial_to_quote"] | t["trial_to_invoice"] | t["demo_after_trial"]
    )
    approved = t["terminal_trial_sent"] | t["eval_access"]
    q[(p == 2) & later] = 4
    q[(p == 4) & ~later & approved & (gap > -1.75)] = 2
    return q


def recheck_renewal(p, s, x, t):
    q = p.copy()
    only = t["notice_without_answer"] | t["last_is_quote"]
    q[(p == 3) & only] = 4
    q[(p == 4) & x["delivery_uncontested"] & ~only] = 3
    return q


def follow_up(p, s, x, t, enabled="atr"):
    q = p.copy()
    if "a" in enabled:
        q = recheck_activation(q, s, x, t)
    if "t" in enabled:
        q = recheck_trial(q, s, x, t)
    if "r" in enabled:
        q = recheck_renewal(q, s, x, t)
    return q


def resetted(p, s, r):
    q = p.copy()
    gap = s[:, 1] - np.max(s[:, [0, 2, 3, 4]], axis=1)
    q[(p == 4) & (r["title_transfer"] | r["terminal_reset"]) & (gap > -1.0)] = 1
    return q


FEATURES = (
    "title_order",
    "start_order",
    "start_send",
    "active_change",
    "active_bill",
    "active_move",
    "active_renew",
    "active_error",
    "request_priceask",
    "request_catalog",
    "after_grant_finance",
    "last_decline",
    "reply_done",
    "title_bill",
    "active_pay",
)


HEADS = ("invoices", "bill_topic", "technical", "trial")


VIEWS = ("action", "semantic")


def negative_masks(y_train, aux_train, x_train):
    """Called only on the training rows of a split."""

    def subtype(*keys):
        return (
            np.char.startswith(aux_train, keys[0])
            if len(keys) == 1
            else np.logical_or.reduce([np.char.startswith(aux_train, k) for k in keys])
        )

    return {
        "invoices": (3, subtype("Invoice")),
        "bill_topic": (3, x_train["title_bill"] | x_train["active_bill"] | x_train["active_pay"]),
        "technical": (0, subtype("Tech support", "Inquiry", "Invoice")),
        "trial": (2, subtype("Invoice", "Quote", "Inquiry", "Demo")),
    }


def apply(
    initial,
    a,
    has_reply,
    scores,
    *,
    switches=True,
    guards=True,
    orders=True,
    receipts=True,
    expert=True,
    return_steps=False,
):
    """Apply all decisions to the incoming prediction. Rejected cases cannot re-enter."""
    p = initial.copy()
    assert all(len(v) == len(p) for v in [*a.values(), has_reply, *scores.values()])
    order = a["title_order"] & a["start_order"] & ~has_reply
    response = (
        a["start_send"]
        & has_reply
        & ~(
            a["active_change"]
            | a["active_bill"]
            | a["active_move"]
            | a["active_renew"]
            | a["active_error"]
        )
    )
    price = a["request_priceask"] | a["request_catalog"]
    admin = a["after_grant_finance"]
    change = a["reply_done"] & a["active_move"]
    refusal = a["last_decline"]
    steps = {}
    if guards:
        p[(initial == 2) & price & ((scores["trial"] <= 0) if expert else True)] = 4
        p[(initial == 0) & admin & ((scores["technical"] <= 0) if expert else True)] = 4
        p[(initial == 3) & refusal] = 4
    if switches:
        p[change & ((initial == 3) | ((initial == 0) & admin))] = 1
    steps["review"] = p.copy()
    if orders:
        check = order & np.isin(initial, [3, 4]) & ~refusal
        if expert:
            p[check] = np.where(scores["invoices"][check] > 0, 3, 4)
        else:
            p[check] = 3
    steps["order"] = p.copy()
    if receipts:
        check = response & (initial == 4) & ~refusal
        p[check & ((scores["bill_topic"] > 0) if expert else True)] = 3
    steps["joint"] = p
    return steps if return_steps else p


def initial(core, semantic, pair_scores, vote, cues, flags, has_reply):
    logits = (core + semantic) * 0.5
    pred = review.classify(logits, cues)
    # routes() adds an offset. A -0.50 threshold means adding +0.50.
    pred = update_scores(pred, core, pair_scores, -CFG["renewal_cut"], -CFG["trial_cut"])
    stages, intents, resolution = flags
    pred = resetted(follow_up(pred, logits, stages, intents), logits, resolution)
    reset = pred == 1
    decision = pred.copy()
    reject = (review.classify(semantic, cues) == 4) & (semantic[:, 4] - semantic[:, 1] > 0.5)
    decision[reset & reject] = 4
    short = (~has_reply) & np.isin(pred, [0, 1]) & np.isin(vote, [0, 1])
    decision[short] = vote[short]
    return decision
