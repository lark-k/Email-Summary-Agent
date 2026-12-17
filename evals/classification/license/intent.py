"""Coarse roles, explicit actions and their order. No sender, date or label is used."""

import re
from functools import lru_cache

import numpy as np

from . import review, stages


def scan(r, s):
    return bool(re.search(r, s))


@lru_cache(maxsize=16000)
def tag(text):
    t = review.normalize(text)
    e = stages.turn_events(text)
    z = set()
    if not t.strip():
        return frozenset()
    if (
        "renewal_fulfilled" in e
        or ("deliver_renew" in e and "invoice" in e)
        or scan(
            (
                r"(?:we have|we've|i have|i've).{0,35}(?:renewed|extended).{0,30}(?:license|"
                r"subscription)"
            ),
            t,
        )
    ):
        z.add("renewal_sent")
    if "issued_new" in e and "renewal_sent" not in z:
        z.add("new_sent")
    if "reminder_sent" in e:
        z.add("remind")
    if "auto" in e:
        z.add("machine")
    if "reset_ask" in e:
        z.add("reset")
    if "direct_error" in e or "reported_error" in e:
        z.add("fault")
    if "trial" in e:
        z.add("trial")
    if scan(
        (
            r"(?:thank you for trying|here (?:is|are).{0,40}(?:trial|evaluation)|(?:free "
            r")?trial (?:license )?(?:information|details|serial|key)|(?:we have|we've|i "
            r"have|i've|we (?:will|can)|happy to|pleased to|hereby|has been).{0,"
            r"50}(?:issued?|grant\w*|extended|sent|offer\w*|give\w*|provid\w*).{0,"
            r"50}(?:trial|evaluation)|(?:evaluation|trial|test) (?:license|period|access|"
            r"agreement).{0,35}(?:valid|grant\w*|extended|provided|issued|attached|"
            r"activat\w*|expire\w*)|(?:please find|[as]ttach\w*|enclosed).{0,"
            r"45}(?:evaluation|trial|test) agreement|已提供试用|试用已延长)"
        ),
        t,
    ):
        z.add("trial_sent")
    if scan(
        (
            r"(?:academic|education\w*|student\w*|university|teaching|professor|classroom|"
            r"research).{0,90}(?:trial|evaluation|access for free)|(?:trial|evaluation).{0,"
            r"90}(?:academic|education\w*|student\w*|university|teaching|professor|"
            r"classroom|research)|学术试用"
        ),
        t,
    ):
        z.add("edu_trial")
    if scan(
        (
            r"(?:request|would like|interested in|please|want|need|access to|is it "
            r"possible|possibility|provide us|provide me|can i|can we|how (?:to|can)|could "
            r"we|would it be possible).{0,36}(?:trial|evaluation|test (?:license|period|"
            r"access))|(?:trial|evaluation) (?:extension|request|license request)|申请试用"
        ),
        t,
    ):
        z.add("trial_request")
    if scan(
        (
            r"(?:trial|evaluation) (?:period|license|access|version|key).{0,45}(?:extended|"
            r"expire\w*|expiring|additional|longer|another|days|weeks)|(?:extend\w*|"
            r"expired|longer|additional|another|more time|expiration date).{0,45}(?:trial|"
            r"evaluation)|试用.{0,12}(?:延期|到期)"
        ),
        t,
    ):
        z.add("trial_term")
    if "demo" in e and "trial_sent" not in z:
        z.add("demo")
    if "quote_sent" in e and not z & {"renewal_sent", "new_sent", "remind", "trial_sent"}:
        z.add("quote_sent")
    if "ask_quote" in e and not z & {"renewal_sent", "new_sent", "remind", "trial_sent"}:
        z.add("ask_quote")
    if "order_placed" in e:
        z.add("purchase_order")
    if "declined" in e:
        z.add("decline")
    if "order_renewal" in e or scan(
        (
            r"(?:approve\w*|renewal confirmed|proceed with|we are happy to renew|happy to "
            r"continue|accepted your (?:offer|quotation)|renew (?:it|them)|(?:confirm|"
            r"renew).{0,12}(?:same|unchanged)|yes.{0,25}(?:renew|extend|proceed))|确认续费"
        ),
        t,
    ):
        z.add("accept")
    if "renew" in e and "trial" not in e:
        z.add("renew")
    if "order_attachment" in e and "renew" in e:
        z.add("renewal_order")
    if scan(
        (
            r"(?:number of|additional|add\w*|more|extra|increase|decrease|reduc\w*|"
            r"change).{0,26}(?:seats|licenses?|users?).{0,26}(?:renew|subscription)|"
            r"(?:renew|extend).{0,50}(?:additional|add |users|seats|instead of)|(?:changes|"
            r"same).{0,15}(?:quantity|number of licenses)"
        ),
        t,
    ):
        z.add("seats")
    if scan(
        (
            r"(?:we|i|customer|client|user) (?:have |had |has )?(?:paid|made the payment|"
            r"processed the payment|will pay|sent the payment)|payment (?:has been|was) "
            r"(?:made|processed|sent)|(?:forwarded|passed).{0,33}(?:payable|payment)|已付款"
        ),
        t,
    ):
        z.add("paid")
    if scan(
        (
            r"(?:overdue|outstanding|unpaid|past due|remit|kindly check|follow up|not yet "
            r"received|not received).{0,35}(?:invoice|payment|funds|amount)|payment "
            r"(?:reminder|status|of the attached)|invoice.{0,32}(?:unpaid|overdue|"
            r"outstanding)|逾期|催款"
        ),
        t,
    ):
        z.add("collect")
    if scan(
        (
            r"(?:correct\w*|chang\w*|revis\w*|updat\w*|wrong|missing|invalid|different|new|"
            r"amend\w*|re-?issu\w*|duplicate|cop\w*|resend\w*|did not receive|not "
            r"received).{0,40}(?:invoice|billing|vat|tax|address)|(?:invoice|bill\w*).{0,"
            r"45}(?:correct\w*|amend\w*|wrong|revis\w*|change[sd]?|update[sd]?|vat|tax|"
            r"address)|修改发票|重开发票"
        ),
        t,
    ):
        z.add("correct_bill")
    if "invoice_action" in e:
        z.add("ask_invoice")
    if "finance" in e:
        z.add("finance")
    if "free_invoice" in e:
        z.add("invoice")
    if "remind" in z:
        z -= {"accept", "seats", "ask_invoice", "ask_quote", "quote_sent", "correct_bill"}
    if z & {"new_sent", "renewal_sent", "trial_sent"}:
        z -= {"ask_invoice", "ask_quote", "correct_bill", "purchase_order", "finance", "invoice"}
    if scan(
        (
            r"(?:pay\w*|buy\w*|order\w*|purchas\w*|subscrib\w*|quot\w*|invoice).{0,"
            r"35}(?:license|version|subscription)|(?:licenses?|subscription).{0,"
            r"26}(?:purchas\w*|invoice|quote|order)|ready to (?:purchase|order)|想购买"
        ),
        t,
    ):
        z.add("shop")
    # Installation or support instructions alone are not reports of malfunctions.
    for sentence in review.SENTENCE.split(text):
        t = review.normalize(sentence)
        if not t:
            continue
        a = review._sentence(t)
        if a & {"standard", "polite"} and not a & {"attempt", "possession", "service"}:
            continue
        if (
            a & {"activate", "key"}
            and "error" in a
            and a & {"possession", "attempt", "screen", "service"}
        ):
            z.add("key_rejected")
        if "service" in a and "error" in a:
            z.add("unavailable")
        if "install" in a and "error" in a and not a & {"activate", "key"}:
            z.add("failed_setup")
        if "reset" in a and a & {"req", "transfer", "equip"}:
            z.add("request_move")
        if "trial" in a and "fault" in a and "attempt" in a:
            z.add("trial_problem")
    return frozenset(z)


def ordered(r):
    title = tag(r["subject"])
    rows = [tag(t) for t in (r["opening"], *r["replies"])]
    initial, end = rows[0], rows[-1]
    follow = set().union(*rows[1:])
    all_e = set.union(set(title), *rows)
    ans = {}

    def last(terms):
        return max((i for i, u in enumerate(rows) if u & terms), default=-1)

    def after(one, two):
        return last(one) > last(two) >= 0

    def put(k, x):
        ans[k] = int(bool(x))

    trial = {"trial_request", "trial_sent", "trial_term", "edu_trial"}
    business = {
        "renewal_sent",
        "new_sent",
        "ask_quote",
        "quote_sent",
        "ask_invoice",
        "invoice",
        "finance",
        "purchase_order",
        "collect",
        "correct_bill",
    }
    finance = {"collect", "correct_bill", "ask_invoice", "invoice", "finance"}
    error = {"fault", "key_rejected", "reset", "trial_problem", "request_move", "failed_setup"}
    serious = {"collect", "correct_bill", "decline"}
    order = {"renewal_order", "purchase_order", "accept", "paid"}
    trial_entry = bool((initial | title) & {"trial", "trial_sent"})
    renewal_topic = bool(all_e & {"renew", "renewal_order", "renewal_sent", "remind"})
    for role in [
        "trial_sent",
        "trial_request",
        "edu_trial",
        "trial_term",
        "ask_quote",
        "correct_bill",
        "collect",
        "accept",
        "renewal_order",
        "purchase_order",
        "paid",
        "key_rejected",
        "request_move",
        "failed_setup",
        "unavailable",
    ]:
        put(role, role in all_e)
        put("reply_" + role, role in follow)
        put("terminal_" + role, role in end)
    put("commercial_after_trial", trial_entry and (follow & business) and not end & trial)
    put("demo_after_trial", trial_entry and "demo" in follow and not end & (trial | {"trial"}))
    put(
        "trial_to_purchase",
        trial_entry and "new_sent" in follow and not after({"trial_sent"}, {"new_sent"}),
    )
    put(
        "trial_to_quote",
        trial_entry and "quote_sent" in follow and not after({"trial_sent"}, {"quote_sent"}),
    )
    put("trial_to_invoice", trial_entry and (end & finance) and not end & (trial | {"trial"}))
    put("trial_turned_technical", trial_entry and follow & error and not end & trial)
    put("trial_after_quote", after({"trial_sent"}, {"ask_quote", "quote_sent", "purchase_order"}))
    put("offer_at_end", "trial_sent" in end and not end & (business | error))
    put("still_trial", end & trial and not end & (business | {"new_sent", "failed_setup", "reset"}))
    put("eval_access", "edu_trial" in all_e and not all_e & (business | error))
    put("asked_for_eval", "trial_request" in all_e and not all_e & (business | error))
    put("renewal_after_price", after({"renewal_sent"}, {"remind", "ask_quote", "quote_sent"}))
    put(
        "renewal_resolution",
        "renewal_sent" in follow
        and not after(serious | error | {"new_sent", "invoice", "quote_sent"}, {"renewal_sent"}),
    )
    put("renewal_from_purchase", "purchase_order" in all_e and "renewal_sent" in follow)
    put("renewal_from_quote", "quote_sent" in all_e and "renewal_sent" in follow)
    put("price_after_accept", after({"quote_sent"}, order))
    put("last_is_quote", "quote_sent" in end and not end & order)
    put("accept_after_quote", after(order, {"ask_quote", "quote_sent", "remind"}))
    put("paid_after_renewal", after({"paid"}, {"renewal_sent"}))
    put("payment_only", after(finance, {"renewal_sent"}) and not after(order, {"renewal_sent"}))
    put("new_after_renewal", after({"new_sent"}, {"renewal_sent", "remind"}))
    put("admin_after_renewal", after(serious, {"renewal_sent", "remind"}))
    put("issue_after_renewal", after(error, {"renewal_sent"}))
    put("change_of_quantity", renewal_topic and "seats" in follow)
    put("confirmed_renewal", renewal_topic and all_e & order and not (all_e & serious))
    put(
        "processing_only",
        "purchase_order" in all_e
        and not (all_e & (finance | {"new_sent", "quote_sent", "trial_sent"})),
    )
    put("payment_demand", renewal_topic and all_e & serious)
    put(
        "commercial_only",
        renewal_topic
        and not all_e & (order | {"renewal_sent"})
        and all_e & (business | {"remind"}),
    )
    put(
        "request_not_quote",
        renewal_topic
        and all_e & order
        and not all_e & {"ask_quote", "quote_sent", "decline", "correct_bill", "collect"},
    )
    put("notice_without_answer", ("remind" in initial or "remind" in title) and not follow)
    put(
        "technical_after_sale", after({"key_rejected", "unavailable"}, {"new_sent", "renewal_sent"})
    )
    put("after_reset", after({"key_rejected", "unavailable"}, {"request_move", "reset"}))
    put("moved_after_error", after({"reset", "request_move"}, {"fault", "key_rejected"}))
    put("set_up_only", "failed_setup" in all_e and not all_e & {"fault", "key_rejected"})
    put("signed_off", last({"renewal_sent", "new_sent", "trial_sent"}) > last(error) >= 0)
    put(
        "added_key_error",
        after({"fault", "key_rejected", "unavailable"}, {"new_sent"})
        and not follow & {"reset", "request_move"},
    )
    put("issue_then_additional", after({"new_sent"}, {"fault", "key_rejected", "unavailable"}))
    return ans


def encode(rows):
    try:
        data = [ordered(row) for row in rows]
        keys = sorted(data[0])
        return keys, np.array([[r[k] for k in keys] for r in data], dtype="u1")
    finally:
        tag.cache_clear()
        stages.parse.cache_clear()
