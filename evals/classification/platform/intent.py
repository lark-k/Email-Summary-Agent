"""Attachment, purchase and question cues for an incoming post."""

import re

import numpy as np

from .markers import PATTERNS
from .text import messages

HINTS = [
    (
        "Desktop technical support",
        (
            "I cannot open the submission file on my workstation. Help me fix an error in "
            "the desktop viewer."
        ),
        (
            "How do I install the software on my computer? The application crashes or "
            "won't display the document."
        ),
    ),
    (
        "Enterprise technical support",
        (
            "Our web server and admin portal are inaccessible. Help with enterprise "
            "deployment or user accounts."
        ),
        "We need help upgrading our enterprise server, SQL database, service or corporate network.",
    ),
    (
        "Reset registration",
        "Move the license to a replacement computer. Reset or release the existing device.",
        "Please deactivate the old machine before registering a new device.",
    ),
    (
        "Activation problem",
        "The activation code fails and the application refuses the registration key.",
        "Our license will not activate. The key says invalid.",
    ),
    (
        "Mobile application support",
        "The app on a phone or tablet does not work.",
        "I have a problem with the mobile version of this application.",
    ),
    (
        "Renewal invoice",
        "We confirm the renewal for another year. Please send the invoice for payment.",
        (
            "How do I pay for continuing our existing subscription? Attached is the "
            "purchase order for renewal."
        ),
    ),
    (
        "New purchase invoice",
        (
            "Please bill us for a new order. We are ready to buy and need the invoice, "
            "credit card link or payment details."
        ),
        (
            "We submitted a purchase order for additional licenses. Here is proof of "
            "payment for the order."
        ),
    ),
    (
        "Product information",
        (
            "Could you clarify product features, licensing terms, compatibility and "
            "general pricing? I have a question."
        ),
        "We need information on policies, options, the agreement and supported product versions.",
    ),
    (
        "Free trial request",
        (
            "I want to try the product. Please provide a free evaluation license to test "
            "before buying."
        ),
        "Can I have temporary trial access for evaluation?",
    ),
    (
        "Renewal quotation",
        "Please send me a price quotation to renew our subscription for another year.",
        "Could you revise the renewal quote and price for extending our existing licenses?",
    ),
    (
        "New purchase quotation",
        (
            "Could you provide a quotation for additional licenses? I need a formal price "
            "proposal for new users."
        ),
        "We want to buy the product. Please give us a price quote for the initial purchase.",
    ),
    (
        "Product demonstration",
        (
            "Can you show us the software in a live demonstration? Please schedule a "
            "guided walkthrough."
        ),
        "We would like a demo of the product for our team. What meeting times are available?",
    ),
]


def cue(ll):
    t, posts = messages(ll)
    assert len(posts) == 1 and posts[0][0] == "C"
    _, s, ft, mode = posts[0]
    text = t + " " + s

    def has(p, field=s):
        return bool(re.search(p, field))

    def either(p):
        return has(p, text)

    renewal = (
        r"\brenew\w*|extension|expir\w*|another year|continu\w* (?:subscription|licen)|续[费期]"
    )
    quote = r"\b(?:quotes?|quotation[s]?|estimates?|rfq|proposals?)\b|报价"
    invoice = r"\binvoic\w*|\breceipt\b|pro.?forma|发票"
    cost = r"\b(?:prices?|pricing|costs?|fees?|pay|discount|budget)|how much|价格|费用"
    ask = (
        r"(?:please|kindly|provide|could|can you|need|request|send|share|give|obtain|"
        r"like to (?:get|have)|require|looking for)"
    )
    exp = either(renewal)
    more = has(
        r"(?:additional|extra|another|new|add(?:ing)?) (?:num |one |two |more "
        r")?(?:user|licen[cs]|seat|cop(?:y|ies))|新增"
    )
    is_extend = exp and not more
    q, i = (9, 5) if is_extend else (10, 6)
    qask = has(ask + r".{0,80}" + r"(?:" + quote + r")") or has(
        r"\brfq\b|quotation request|quote request|request for (?:a )?quote", t
    )
    iask = has(ask + r".{0,56}(?:" + invoice + r")") or has(
        r"invoice (?:details|reference|number|dated)|payment (?:instructions|link|method)"
    )
    price = either(cost)
    refusal = has(
        r"(?:not|no longer|won.t|declin\w*|cancel\w*|no need|don.t|discontinu\w*)\b.{0,"
        r"40}(?:renew|extend|continu|purchas|licen[cs]|subscription)|(?:licen[cs]e|"
        r"subscription).{0,20}not (?:be )?renew|不(?:再)?续"
    )
    commit = (
        has(
            r"(?:proceed|move forward|go ahead|process (?:my|our|the) order|purchase order|"
            r"\bp\.?o\.?\b|approve\w*|confirm (?:we|the|my|our)|would like to renew|wish "
            r"to renew|please renew|renew (?:my|our|these)|we will renew|order (?:a |one |"
            r"the )?licen[cs]e|place (?:an|the|my|our) order)"
        )
        or "pofile" in ft
    )
    payment = has(
        r"\b(?:payment|paying|paid|pay|remittance|wire transfer|credit card|bank "
        r"details|bank account|bill\w* address|billing|transaction)\b|已付|开票"
    )
    discount = has(
        r"discount|update.{0,40}quot|revis\w*.{0,35}quot|quot\w*.{0,30}(?:chang|revis)|"
        r"negotiat|best price"
    )
    trial = either(r"\btrial\w*|evaluation|试用")
    demo = either(r"\b(?:demo\w*|walk.?through|presentation|showcase)\b|演示")
    booking = (
        has(
            r"\b(?:time ?zone|availability|available|schedule|invite|session|arrange|"
            r"tomorrow|set up|meeting|teams|call)\b|预约"
        )
        or "calendar" in ft
    )
    ask_demo = has(
        r"(?:interested|would|like|can|please|schedule|provide|arrange|request|want|"
        r"need|could|set up|have).{0,70}(?:\bdemo|walk.?through|product presentation|"
        r"演示)"
    )
    fault = has(
        r"\b(?:error|crash\w*|fail\w*|unable|problem|cannot|not work|malfunction|"
        r"troubleshoot|resolve|bug|issue)\b|报错|故障"
    )
    question = has(
        r"clarif|policy|agreement|contract|compatib|support\w* (?:date|end|until|"
        r"version)|features?|whether|requirements?|end of (?:support|life)|terms and "
        r"conditions|differences?|able to confirm|want to know|would like to know|is "
        r"(?:there|it) (?:any|a |possible)|支持.*版本|协议"
    )
    qtitle = has(quote, t)
    ititle = has(invoice, t)
    qty = has(
        r"\b(?:one|two|three|num|single|multiple|additional|extra|another|a few)\b.{0,"
        r"25}(?:seats?|licen[cs]es?|users?)"
    )
    purchase = has(r"\bpurchas\w*|buy\w*|acqui\w*|order\b")
    stage = np.zeros(12)
    deal = stage.copy()
    doc = stage.copy()
    policy = stage.copy()
    askq = stage.copy()
    meeting = stage.copy()
    detect = stage.copy()
    if exp:
        stage[[5, 9]] += 1
        if has(renewal) and not more:
            stage[[6, 10]] -= 0.75
    if more:
        stage[[6, 10]] += 1
        if not has(renewal):
            stage[[5, 9]] -= 0.75
    if (payment or iask or commit) and not refusal:
        deal[i] += 1.5
        if not qask:
            deal[q] -= 1.0
        if qtitle and is_extend and (payment or iask or commit):
            deal[5] += 0.8
    if qtitle and exp and not has(quote) and not qask and not refusal:
        deal[5] += 0.65
        deal[9] -= 0.65
    if iask or ("ifile" in ft and payment):
        doc[i] += 1.5
        if not qask:
            doc[q] -= 1.0
    if (qask or discount) and not iask and not payment:
        doc[q] += 1.6
        if not commit:
            doc[i] -= 0.7
    if refusal:
        policy[7] += 2
        policy[[5, 9]] -= 1.25
    if question and not fault and not (iask or ask_demo or qask):
        policy[7] += 1.3
        if ititle or qtitle:
            policy[i] -= 0.6
        if not purchase and not payment:
            policy[[0, 1]] -= 0.4
    if price and not (payment or iask or commit or qask):
        if qty or more:
            askq[q] += 1.2
        elif not (purchase or qtitle or ititle):
            askq[7] += 1.0
    if qask and not is_extend:
        askq[10] += 1.0
    if demo:
        meeting[11] += 1 if ask_demo else 0.4
        if booking:
            meeting[11] += 1.5
    if booking and not demo and trial and not (commit or fault or qask):
        meeting[11] += 0.7
    if fault and not question:
        detect[[0, 1]] += 1.0
        detect[1 if either(r"\benterprise|server|database|shared|network|admin portal") else 0] += (
            0.5
        )
    if either(r"\bdesktop|workstation") and not either("enterprise"):
        detect[0] += 0.4
    if trial and not (demo or fault or payment or price or question):
        detect[8] += 0.8
    # Reusable evidence about ambiguity, not a source of probable answers from later messages.
    flags = [
        len(s) < 35,
        len(s) < 120,
        len(s) > 700,
        mode == "preview",
        qtitle,
        ititle,
        exp,
        qask,
        iask,
        commit,
        payment,
        refusal,
        discount,
        more,
        price,
        booking,
        ask_demo,
        demo,
        trial,
        qty,
        purchase,
        fault,
        question,
        qtitle and (iask or commit or payment or refusal),
        ititle and (question or qask or fault),
        qtitle and exp,
        price and (meeting[11] > 0 or trial),
        not s,
        not (qask or iask or payment or booking or ask_demo or fault or commit or question),
        bool(ft),
        bool("qfile" in ft),
        bool("ifile" in ft),
    ]
    return dict(
        term=stage,
        commit=deal,
        doc=doc,
        policy=policy,
        money=askq,
        meeting=meeting,
        support=detect,
        flags=np.asarray(flags, float),
    )


CUT = re.compile(
    r"\b(?:best regards|kind regards|warm regards|yours sincerely|sincerely yours|"
    r"thanks and regards|please consider the environment|confidentiality notice|"
    r"this (?:message|e.?mail) (?:and|is|contains)|please do not print|unsubscribe|"
    r"e.?mail disclaimer|privileged information|sent from my|disclaimer)\b"
)


BOUNDARY = re.compile(
    r"(?<=[.?!。？！])\s+|\s*\|\s*|(?=\b(?:could you|would you|can you|i would "
    r"like|we would like|would it|please let|can i|is there)\b)"
)


REPLY = re.compile(
    r"\b(?:please|kindly|could|interested|would|can you|i need|we need|need|want|"
    r"request|send us|provide|would it|how do|what is|tell us)\b"
)


DIRECT = re.compile(
    r"\b(?:quot\w*|price|pric\w*|invoice\w*|renew\w*|payment|demo\w*|walk.?through|"
    r"trial|billing|upgrade|install\w*|train\w*|agreement|confirm|version|"
    r"trouble\w*|unable|offer|another|additional|cost|fees?|cancell?\w*|discount|"
    r"requirements?|receipt|purchase|credit card)\b"
)


def sentences(text):
    lead = CUT.split(text, maxsplit=1)[0].strip()
    chunks = [s.strip(" ,:") for s in BOUNDARY.split(lead[:1800])]
    ranked = []
    for j, s in enumerate(chunks):
        if not s or len(s) < 6:
            continue
        v = (
            1.65 * int(bool(REPLY.search(s)))
            + 1.0 * int("?" in s)
            + 1.35 * int(bool(DIRECT.search(s)))
            + 1.2 * int(bool(PATTERNS["fault"].search(s)))
            + 0.65 * int(bool(PATTERNS["general"].search(s)))
            + 0.40 * int(bool(PATTERNS["acquire"].search(s)))
            - 0.28 * int(len(s) < 18)
            - 0.1 * j
        )
        ranked.append((v, j, s))
    if not ranked:
        return lead[:400]
    order = sorted(ranked, key=lambda item: (-item[0], item[1]))
    chosen = [order[0]]
    if len(order) > 1 and (order[1][0] >= 0.65 or len(order[0][2]) < 45):
        chosen.append(order[1])
    return " ".join(t[2] for t in sorted(chosen, key=lambda t: t[1]))[:520]


def one(ll):
    title, posts = messages(ll)
    assert len(posts) == 1 and posts[0][0] == "C"
    _, body, ft, _ = posts[0]
    core = sentences(body)
    if len(core) < 10:
        core = (title + " " + core).strip()
    category = " ".join(sorted(ft - set(["file", "pdf"])))
    return (core + "\n" + category).strip()
