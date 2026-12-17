"""Action-specific outcome cues, read from individual message turns only."""

import re
from functools import lru_cache

import numpy as np

from . import review

PATTERNS = {
    "reset_done": (
        r"(?:license|serial (?:number|key)|key|code|activation).{0,60}(?:has been|was|"
        r"have been|is now|has now been|successfully|already) (?:successfully |now "
        r")?(?:reset|deactivated|released|unbound)|(?:we(?:'ve| have)?|i(?:'ve| have)?|"
        r"successfully|already).{0,28}(?:reset|deactivated|released|unbound).{0,"
        r"36}(?:license|serial|key|activation)|reset (?:for|to allow|for the purpose "
        r"of) (?:a |the )?(?:re-?activation|activation)|(?:can now|may now|now be able "
        r"to) (?:re)?activate|已重置|已解绑"
    ),
    "move_device": (
        r"(?:new|another|different|old|previous|second|other|former|replacement|"
        r"replaced|change|stolen|lost|broken|newly installed)\s+(?:windows |company |"
        r"work )?(?:computer|machine|device|laptop|pc\b|workstation|desktop|macbook|"
        r"mac\b)|(?:computer|machine|device|laptop|pc\b).{0,30}(?:changed|stolen|"
        r"reinstalled|replaced|lost|broken|crashed|no longer)|换电脑|更换设备"
    ),
    "move_person": (
        r"(?:new|changed|another|old|former|previous|leaving|other) (?:user|employee|"
        r"colleague|staff|account|team member)|(?:user|employee|colleague).{0,"
        r"30}(?:left|resigned|leave|retired|no longer)|换人|更换用户"
    ),
    "transfer": (
        r"(?:transfer\w*|move|assign\w*|migrat\w*|switch\w*|re-?assign\w*|pass (?:on|"
        r"over)).{0,40}(?:key|licens\w*|activation|user|serial|seat|another|computer|"
        r"new|machine|device)|(?:license|licensing|serial|activation|key).{0,"
        r"40}(?:transfer\w*|re-?assign\w*|mov(?:e|ed|ing)|switch\w*|migrat\w*)|"
        r"转移授权|迁移授权"
    ),
    "activate": (
        r"\b(?:re-?activat\w*|in use|de-?activat\w*|reset\w*|serial numbers?|license "
        r"keys?)\b|激活|解绑|重置"
    ),
    "request": (
        r"(?:please|could|would|help|assist|kindly|can (?:you|i|we)|need|want|request|"
        r"how (?:do|can|to)|able|require).{0,62}(?:re-?activat\w*|de-?activat\w*|"
        r"reset\w*|release|transfer\w*|mov(?:e|ing)|use (?:it|the |my |our ))|"
        r"(?:de-?activat\w*|reset|transfer).{0,24}(?:please|request|possible|needed)|"
        r"请重置|请解绑"
    ),
    "reset": r"\b(?:reset\w*|de-?activat\w*|unbind|unregister)\b|重置|解绑",
    "serial": (
        r"\b(?:serials?|keys?|activation codes?|license number|licensing|license)\b|"
        r"\[id\]|序列号|密钥"
    ),
    "in_use": (
        r"already (?:been )?(?:activated|registered|used|in use)|activation limit|"
        r"maximum number|reached the limit|occupied|已激活|已占用"
    ),
    "ordinary": (
        r"if you (?:want|wish|need|would like|have|experience)|if (?:the|any|your)|"
        r"feel free|note that|please note|make sure|prior to|before activating|you can "
        r"(?:also|only)|for (?:any|further|more) (?:information|questions|assistance)|"
        r"in case (?:of|you)|如有|如果"
    ),
    "admin": (
        r"\binvoice\w*|\bquot(?:ation|e)\w*|\bpurchase order\w*|\bbilling|[ -]payment |"
        r"\bprice|\bdiscount\w*|发票|报价"
    ),
    "file": r"offline|activation file|manual activation|离线",
    "ask_about_invoice": (
        r"(?:invoice|payment|billing|address|tax).{0,50}(?:not correct|invalid|wrong|"
        r"vat|miss\w*|error|change[ds]?|instead|update[ds]?)|(?:change|update|correct|"
        r"resend|different|copy|reissue|attach again|new|revised|duplicate).{0,"
        r"42}(?:invoice|billing|vat|tax number)|付款信息|开票信息"
    ),
    "new_sale": (
        r"(?:thank you for (?:your |the )?purchase|new license (?:and|information)|new "
        r"subscriptions?|additional licenses?|new license key|(?:you can|to|please) "
        r"purchase (?:the|an?|our))|新购授权"
    ),
    "renewal_out": (
        r"renewal license (?:key|information|details|and invoice)|(?:thank you for "
        r"(?:the |your )?renewal|renewed license|have renewed|renewal was processed|"
        r"renewal (?:has|have) been|extended (?:the|your) (?:license|subscription)|"
        r"license (?:has been|was) renewed)|已为.{0,12}续费"
    ),
    "deliver_key": (
        r"(?:serial numbers?|license details|license key|license information).{0,"
        r"50}(?:sent|attached|valid|end[ -]?user|forwarded|e-?mailed)|(?:e-?mailed|"
        r"sent|attached|issued|forwarded).{0,50}(?:license details|license information|"
        r"license key|serial number|end[ -]?user)"
    ),
    "reminder": (
        r"(?:due for renewal|renewal reminder|expires? in|will expire on|reminder.{0,"
        r"35}expir|expiration reminder)|到期提醒"
    ),
    "will_renew": (
        r"(?:we|i|customer|client|end[ -]?user|school|company|user|they|institution) "
        r"(?:would like to|intend\w* to|want\w* to|will|wish\w* to|decided to|need\w* "
        r"to|ready to|agree\w* to|approved|ha(?:s|ve) agreed to).{0,45}(?:renew|"
        r"extend)|(?:please|kindly|go ahead|proceed|confirm|approved|we can|intend "
        r"to).{0,22}(?:with (?:the |my |our |an? )?)?(?:renewal|renew (?:it|the|my|our|"
        r"this|those|all|these|for)|extend (?:it|the|my|our))|(?:renewal|extension).{0,"
        r"20}(?:confirmed|approved|authorized|accepted)|确定续费|同意续期"
    ),
    "negative": (
        r"(?:not|no longer|don't|won't|declin\w*|cancelled|canceling|discontinu\w*).{0,"
        r"38}(?:renew|extend|need|continu|purchas\w*)|decision not|不再续"
    ),
    "renew": r"\b(?:renew\w*|extended|extension|expired|maintenance|extend|validity)\b|续[期约费]",
    "price": r"\b(?:quotation|quote|discount|pricing|price)\b|报价|询价",
    "invoice": r"\binvoic\w*|billing address|\bvat\b|发票",
    "payment_done": (
        r"payment (?:is|has been|was|will be) (?:sent|transferred|paid|made|processed)|"
        r"(?:we|i|client|customer|school|they).{0,22}(?:paid|will pay|can pay|made the "
        r"payment|sent the payment)|(?:forwarded|sent|submitted).{0,24}(?:for payment|"
        r"payable|to (?:our )?accounting)|已付款"
    ),
    "balance": (
        r"(?:unpaid|past due|payment reminder|overdue|outstanding|not received.{0,"
        r"14}payment|awaiting.{0,14}payment|payment (?:for|status)|outstanding amount|"
        r"when (?:we|can) .{0,12}payment)|催款"
    ),
    "purchase": (
        r"\bpurchase order\b|\bpo\b|order confirmation|order number|new order|(?:order|"
        r"po) (?:no\b|#)|sales order|\battached.{0,20}order\b|采购单|订单"
    ),
    "placed": (
        r"(?:confirm|please|find|see|attached|accept|reference|sent|process).{0,"
        r"45}(?:\bpo\b|the order|purchase order|order confirmation|our order)|(?:order|"
        r"po\b).{0,38}(?:attached|received|confirmation|confirm|accepted|placed|"
        r"processed|receipt|processing|enclosed|delivery|reference)|附上订单"
    ),
}

RX = {k: re.compile(v) for k, v in PATTERNS.items()}


@lru_cache(maxsize=24000)
def detect(text):
    text = review.normalize(text)
    return frozenset(k for k, v in RX.items() if v.search(text))


def turn(text):
    h = set(detect(text))
    if not h:
        return h
    for v in review.SENTENCE.split(text):
        if len(v) < 5:
            continue
        a = detect(v)
        if "ordinary" in a and "reset_done" not in a:
            continue
        if a & {"move_device", "move_person", "transfer"} and a & {"serial", "activate", "request"}:
            h.add("change_license")
        if a & {"transfer", "move_device"} and a & {"activate", "request"}:
            h.add("reactivate")
        if (
            a & {"transfer", "move_person", "move_device", "serial", "activate"}
            and "reset_done" in a
        ):
            h.add("released")
        if a & {"reset", "transfer"} and "request" in a:
            h.add("formal")
        if "will_renew" in a and not (a & {"price", "negative", "reminder"}):
            h.add("decision")
    if (
        h & {"transfer", "move_device", "move_person"}
        and h & {"serial", "activate"}
        and not h & {"admin", "renewal_out", "new_sale", "reminder"}
    ):
        h.add("handoff")
    if "released" in h and not h & {"admin", "renewal_out", "reminder"}:
        h.add("reset_letter")
    if "purchase" in h and "placed" in h and not h & {"renewal_out", "reminder"}:
        h.add("po")
    if "price" in h and not h & {"renewal_out", "new_sale", "reminder"}:
        h.add("price_action")
    if "invoice" in h and not h & {"renewal_out", "new_sale", "reminder", "deliver_key"}:
        h.add("bill")
    return h


def row_features(r):
    seq = [turn(t) for t in (r["opening"], *r["replies"])]
    title = set(detect(r["subject"]))
    initial = seq[0] | title
    rest = set().union(*seq[1:])
    last = seq[-1]
    all_e = initial | rest
    replies = len(seq) > 1

    def pos(z):
        return max((i for i, v in enumerate(seq) if v & z), default=-1)

    admin = {"bill", "price_action", "balance", "ask_about_invoice"}
    work = {"reset_letter", "change_license", "handoff", "formal", "reactivate"}
    later = (
        set().union(*seq[1:])
        if initial & {"renewal_out", "new_sale", "reminder"}
        else set().union(*seq)
    )
    end_admin = pos(admin) > pos(work)
    approval = {"decision", "payment_done", "po"}
    topic = bool(all_e & {"renew", "renewal_out", "reminder"})
    ordered = bool(all_e & {"purchase", "placed"})
    delivered = bool(rest & {"renewal_out", "deliver_key"})
    declined = "negative" in later
    f = {}

    def put(name, b):
        f[name] = int(bool(b))

    for k in [
        "reset_letter",
        "formal",
        "handoff",
        "reactivate",
        "change_license",
        "released",
        "decision",
        "po",
        "bill",
        "price_action",
        "ask_about_invoice",
        "payment_done",
        "balance",
    ]:
        put(k, k in all_e)
        put("reply_" + k, k in rest)
        put("end_" + k, k in last)
    put("title_transfer", title & {"transfer", "move_device"} and title & {"serial", "activate"})
    put("title_reset", "reset" in title and title & {"serial", "activate"})
    put("moving", later & {"move_device", "move_person", "transfer"} and "change_license" in later)
    put(
        "customer_request",
        later & {"handoff", "reactivate"} and later & {"formal", "request", "released"},
    )
    put("confirmed_reset", later & {"reset_letter"} and not end_admin)
    put(
        "terminal_reset",
        ("reset_letter" in last)
        or (replies and pos({"reset_letter"}) >= len(seq) - 2 and not end_admin),
    )
    put(
        "answer_is_device",
        replies and rest & {"handoff", "reactivate", "change_license"} and not end_admin,
    )
    put(
        "invoice_not_reset",
        pos({"bill", "ask_about_invoice", "price_action", "new_sale", "deliver_key"})
        > pos(work)
        >= 0,
    )
    put("order_title", title & {"purchase"})
    put("quote_title", "price" in title)
    put("renewal_title", "renew" in title)
    put("unanswered_order", ordered and not replies)
    put("order_no_invoice", ordered and "po" in later and not (later & admin))
    put("renewal_po", topic and "po" in all_e)
    put("approved", topic and (later & approval) and not declined)
    put(
        "final_approval",
        topic and (later & approval) and not declined and pos(approval) > pos(admin),
    )
    put(
        "settled",
        topic
        and not declined
        and "payment_done" in later
        and not later & {"balance", "ask_about_invoice"},
    )
    put(
        "delivery_final",
        topic and delivered and pos({"renewal_out", "deliver_key"}) > pos(admin | work),
    )
    put("delivery_order", topic and delivered and ordered)
    put("delivery_payment", topic and delivered and (later & {"payment_done", "decision"}))
    put(
        "billing_follow_up",
        pos(admin) > pos({"renewal_out", "deliver_key"}) >= 0 and not last & approval,
    )
    put("later_collection", topic and later & {"balance", "ask_about_invoice"})
    put("quoted_after_order", pos({"price_action"}) > pos(approval) >= 0)
    put("confirmed_after_quote", pos(approval) > pos({"price_action"}) >= 0)
    put("renewal_refusal", declined and topic)
    put("close_on_price", last & {"price_action"} and not last & (approval | {"deliver_key"}))
    put(
        "renewal_order_only",
        topic and not initial & {"new_sale", "reminder"} and "po" in initial and not replies,
    )
    put(
        "license_after_order",
        ordered and delivered and pos({"renewal_out", "deliver_key"}) >= pos({"po"}) >= 0,
    )
    return f


def encode(rows):
    try:
        data = [row_features(row) for row in rows]
        keys = sorted(data[0])
        return keys, np.array([[v[k] for k in keys] for v in data], dtype="u1")
    finally:
        detect.cache_clear()
