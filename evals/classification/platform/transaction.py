"""Category evidence from observed customer actions, documents, and lifecycle changes."""

import numpy as np


def present(s, tags):
    return bool(s.intersection(tags.split()))


def summarize(row):
    t = row[0][1]
    posts = row[1:]
    f = posts[0][1] if posts else set()
    who = posts[0][0] if posts else "-"

    def aggregate(role):
        return set().union(*(b for r, b in posts if r in role))

    def last(role, tags=None):
        return max(
            (
                i
                for i, (r, b) in enumerate(posts)
                if r in role and (tags is None or present(b, tags))
            ),
            default=-1,
        )

    c, s, u = map(aggregate, ["C", "S", "U"])
    a = t | c | s | u

    def n(role, tags=None):
        return sum(r in role and (tags is None or present(b, tags)) for r, b in posts)

    def has(tags):
        return present(a, tags)

    q = last("CSU", "bid qfile")
    qask = last("C", "askbid")
    qsend = last("S", "offerbid qfile")
    qformal = max(qsend, qask)
    money = last("CSU", "price rate moneyask")
    d = last("CSU", "show")
    ask = last("C", "show")
    booked = last("CSU", "schedule invited calendar confirmed")
    accept = last("C", "schedule invited attend confirmed met calendar")
    give = last("S", "ifile issued")
    order = last("C", "pofile orders settled receiptreq")
    fault = last("CU", "fault repro")
    askinfo = last("C", "explain askinfo vendor")
    neg = last("C", "decline refuse")
    renewal = present(t, "renew ext") or "reminder" in f
    title_quote = "bid" in t
    title_demo = "show" in t
    sale = has("price rate volume buy buying trial term")
    title_invoice = "if" in t
    receipt = give >= 0 or title_invoice
    quote = title_quote or q >= 0
    demo = title_demo or d >= 0
    post_quote = q > max(d, give) and q >= 1
    post_demo = d > max(q, give) and d >= 1
    trigger = present(t | f, "book show") or ask >= 0
    new = (not renewal) and not receipt
    engaged = trigger and booked >= 0
    job = "book" in c or "attend" in c
    interactions = bool(c and s)
    bidreq = "askbid" in t or qask >= 0 or "pastaskbid" in s
    late_quote = last("C", "bid moneyask") > max(give, d, -1)
    service = has("fault repro service")
    dt = dict(
        # Which parts of the transaction are actually observable?
        quote=quote,
        demo=demo,
        renewal=renewal,
        receipt=receipt,
        formal=qformal >= 0,
        qty=has("volume"),
        money=money >= 0,
        docs=has("qfile ifile pofile"),
        deal=has("settled orders pofile receiptreq issued"),
        sale=sale,
        quoteTitle=title_quote,
        bidTitle="askbid" in t,
        demoTitle=title_demo,
        invoiceTitle=title_invoice,
        demoRequest=ask >= 0,
        appointment=booked >= 0,
        customerBook="book" in c,
        customerTime=accept >= 0,
        agreed=engaged,
        bidRequest=bidreq,
        quotaRequest=qask >= 0,
        quoteSent=qsend >= 0,
        priceAsked="moneyask" in c,
        priceOnly=money >= 0 and not quote,
        grant=give >= 0,
        order=order >= 0,
        negative=neg >= 0,
        fault=fault >= 0,
        service=service,
        mixed=demo and quote,
        declaration=has("decline"),
        chat=interactions,
        staffOpen=who == "S",
        clientOpen=who == "C",
        onlyStaff=bool(s and not c and not u),
        help=has("helpto"),
        directed="helpto" in f,
        product=has("product"),
        multi=len(posts) >= 3,
        many=len(posts) >= 6,
        # Avoid mistaking a template or a secondary action for a decision.
        newq=quote and new,
        newreq=new and bidreq,
        reqAndPrice=new and bidreq and money >= 0,
        reqAndQty=new and bidreq and has("volume"),
        qTitleNew=title_quote and new,
        renewQ=renewal and quote,
        renewI=renewal and receipt,
        offerAfter=post_quote,
        offerLast=post_quote and new,
        afterTrial=post_quote and has("trial"),
        saleAfterDemo=demo and max(money, q) > d and d >= 0,
        quoteAfterDemo=demo and qformal > d and qformal >= 0,
        askAfter=late_quote,
        quoteAndSeats=(qask >= 0 and "volume" in c),
        supply=quote and qsend >= 0 and (bidreq or "volume" in c),
        supplyNew=qsend >= 0 and new and not demo,
        staffOnlyQuote=quote and not bidreq and qask < 0,
        plainPrice="moneyask" in c and not bidreq and not demo,
        standalone=money >= 0 and not bidreq and not has("ifile qfile show orders"),
        firmNew=bidreq and qsend >= 0 and new,
        quoteHistory="pastaskbid" in s,
        bareOffer=quote and not bidreq and "conditional" in s,
        followedByOrder=order >= 0 and order > q,
        invoiceAfter=give >= 0 and give > max(q, d),
        invoiceBefore=receipt and max(q, d, neg, askinfo) > give,
        renewalRefuse=renewal and neg >= 0,
        renewDecline=renewal and neg >= 0 and give < neg,
        noInvoice=renewal and give < 0 and order < 0,
        # Sales, scheduling and optional demos
        justOffer=demo and ask < 0 and not title_demo and "offer" in s,
        passive=demo and ask < 0 and not title_demo and accept < 0,
        agreedAfter=booked > d and demo,
        talkedDemo=ask >= 0 and "show" in s,
        clientProposes=ask >= 0 and n("C", "show") >= 2,
        demoAndTime=demo and booked >= 0,
        clientAndTime=ask >= 0 and accept >= 0,
        titleWithTime=title_demo and booked >= 0,
        laterDemo=post_demo,
        lateRequest=ask > max(q, give) and ask > 0,
        requestLast=ask == len(posts) - 1 and ask >= 1,
        earlyDemo=demo and d <= 0,
        loneDemo=demo and not quote and not receipt,
        scheduled=demo and (accept >= 0 or "invited" in s),
        specificDemo=job and demo and "meeting" in a,
        activeDemo=trigger and new and max(q, money) <= d,
        offerTime=demo and booked >= 0 and ask < 0 and not title_demo,
        # Product questions vs use problems
        selfHelp=service and present(c, "fault repro") and not sale,
        tech=service and has("docissue infra ent install account"),
        unresolved=service and "repro" in s,
        techCustomer=fault >= 0 and "helpto" in a,
        technical=present(c, "fault repro") and present(s, "repro action supportfile"),
        issueAfter=fault > max(q, d, give) and fault >= 1,
        passiveSale=sale and not receipt and not bidreq and not engaged,
        questions=askinfo >= 0,
        pureInfo=askinfo >= 0 and fault < 0 and not (bidreq or engaged or receipt),
        general=has("askinfo explain vendor") and not has("bid show ifile issued repro fault"),
        staffGuide="explain" in s and not service,
        extendInquiry=renewal and "explain" in c and order < 0,
        invoiceQuestion=receipt and askinfo > give and order < askinfo,
        contract=has("vendor") and not has("orders settled"),
        technicalInfo=present(c, "explain")
        and fault < 0
        and has("install ent key account docissue"),
    )
    return {k for k, b in dt.items() if b}


GROUPS = [
    "explicit",
    "history",
    "sized",
    "later",
    "fulfilled",
    "asking",
    "meeting",
    "offered",
    "askinfo",
    "working",
    "screen",
]


def cues(row, anchored=False):
    t = row[0][1]
    seq = row[1:]
    f = seq[0][1] if seq else set()
    who = seq[0][0] if seq else "U"

    def agg(rs):
        return set().union(*(b for r, b in seq if r in rs))

    def last(rs, tags):
        return max(
            (j for j, (r, b) in enumerate(seq) if r in rs and present(b, tags)),
            default=-1,
        )

    c, s, u = map(agg, ["C", "S", "U"])
    a = t | c | s | u
    d = summarize(row)
    quote = last("CSU", "bid defq qfile obtain")
    customer = last("C", "askbid obtain")
    seller = last("S", "defq qfile")
    deal = last("C", "pofile orders settled receiptreq")
    payment = last("S", "ifile invoicefile")
    new = "renewal" not in d and "receipt" not in d
    if anchored and "if" not in t and not present(a, "ifile invoicefile") and "renewal" not in d:
        new = True
    request = present(t, "obtain askbid") or customer >= 0
    prior = "histobtain" in s
    price = last("C", "askrate moneyask")
    requestvol = last("C", "newqty")
    money = last("S", "rateinfo money")
    # A demonstration request is distinct from talking through a general issue in a call.
    want = last("C", "wantdemo")
    demo = last("CSU", "show")
    time = last("CSU", "schedule calendar invited")
    assist = last("C", "actualissue repro")
    schedule = last("C", "discuss attend positive")
    qtitle = present(t, "askbid obtain")
    demotitle = "show" in t
    booked = want >= 0 and time >= 0
    p = np.zeros((len(GROUPS), 13))
    (
        explicit,
        history,
        sized,
        later,
        fulfilled,
        asking,
        meeting,
        offered,
        askinfo,
        working,
        screen,
    ) = p
    # Incoming request for a new quote in title or in a late turn. Negotiate after a trial.
    if qtitle and not present(t, "renew ext if"):
        explicit[10] += 2.3
    if new and customer >= 0 and not present(c, "upkeep nothanks"):
        if last("C", "askbid obtain") > max(demo, 0) and requestvol >= 0:
            explicit[10] += 1.8
        elif customer >= 0 and seller > customer and (price < 0 or requestvol >= 0):
            explicit[10] += 0.7
    if new and "neworder" in s and "orders" in t and not present(a, "invoicefile ifile ipay"):
        explicit[10] += 1.35
    if prior and new and not present(c, "nothanks"):
        history[10] += 1.3 if "bid" in s or qtitle else 0.95
        if seller >= 0 and seller >= payment and seller >= demo:
            history[10] += 1.1
    if prior and new and "histaskrate" in s and not c and not present(t, "trial"):
        history[10] += 0.9
    if (
        new
        and (not anchored or customer >= 0 or "newqty" in t or quote >= price)
        and price >= 0
        and present(s, "obtain askbid")
        and not present(c, "nothanks")
    ):
        if "newqty" in t or (who == "S" and price > 0 and "newqty" in s):
            sized[10] += 2.15
        elif "newqty" in c and quote > price and "trial" in a:
            sized[10] += 0.8
        elif "newqty" not in c and len(seq) <= 2 and not request:
            sized[7] += 0.9
    if (
        new
        and "intentbuy" in c
        and "newqty" in c
        and "show" in s
        and want < 0
        and time < 0
        and not present(a, "fault repro")
    ):
        sized[10] += 1.35
    if (
        new
        and "intentbuy" in c
        and present(c, "qty volume")
        and want < 0
        and schedule >= 0
        and not demotitle
        and not present(a, "trial fault repro")
    ):
        sized[10] += 1.1
    # Competing actions. A firm quote after a demo differs from availability after a quote.
    if (
        (not anchored or want >= 0 or demotitle)
        and "demo" in d
        and money > demo
        and price >= 0
        and requestvol >= 0
        and money >= time
        and payment < 0
    ):
        later[10] += 1.9
        later[11] -= 1.65
    if (
        customer > demo
        and customer > 0
        and requestvol >= 0
        and new
        and seller < customer
        and want < 0
    ):
        later[10] += 1.35
    if payment >= 0 and price > payment and requestvol > payment and "intentbuy" in c:
        later[10] += 1.4
    if seller > max(0, payment) and prior and "newqty" in s and not present(t, "renew ext"):
        later[10] += 1.25
    if "demo" in d and seller > demo and (price >= demo or requestvol >= demo):
        later[11] -= 1.3
        if "receipt" in d:
            later[10] += 0.8
    if "quote" in d and not qtitle:
        if "receipt" in d or deal > quote:
            fulfilled[10] -= 1.5
        if (present(c | u, "upkeep renewask") or ("upkeep" in f and "bid" in t)) and not present(
            t, "new"
        ):
            fulfilled[10] -= 1.3
            if not present(t, "if"):
                fulfilled[9] += 0.6
        if (
            not prior
            and (not request)
            and (not present(t | c, "newqty"))
            and (not present(s, "histaskrate"))
        ) and (not (who == "S" and price > 0)):
            fulfilled[10] -= 1.0
        if not request and who == "S" and not prior and "trial" in t and not c and not u:
            fulfilled[7] += 1.15
        if want > seller and want > 0:
            fulfilled[10] -= 1.0
        if not request and not prior and present(a, "contractq") and "nothanks" not in c:
            fulfilled[7] += 0.6
    if (
        ("nothanks" in c or "declinedemo" in c)
        and not present(t, "if")
        and (not anchored or max(seller, payment) < max(last("C", "nothanks declinedemo"), 0))
    ):
        fulfilled[10] -= 0.8
        if not present(c, "actualissue"):
            fulfilled[7] += 0.85
    if "demo" in d:
        if want >= 0 and not present(c, "declinedemo") and new:
            if time >= 0 or demotitle:
                asking[11] += 0.9
            if want > seller and seller >= 0:
                asking[11] += 1.9
            if want > 0 and want > quote and time >= 0:
                asking[11] += 0.65
        if (
            demotitle
            and new
            and not present(c, "declinedemo")
            and not request
            and not (price >= demo and money > demo)
        ):
            asking[11] += 1.0
        if (
            not demotitle
            and "wantdemo" in s
            and schedule >= 0
            and present(s, "positive invited")
            and not present(c, "actualissue declinedemo")
            and new
        ):
            meeting[11] += 1.15
        if (
            new
            and "discuss" in c
            and "wantdemo" in s
            and present(s, "schedule positive")
            and "helpto" not in a
        ):
            meeting[11] += 1.0
        if not demotitle and want < 0 and not booked:
            offered[11] -= 1.45
        if "declinedemo" in c:
            offered[11] -= 2.0
        if "helpto" in a and not demotitle:
            offered[11] -= 0.8
        if present(a, "actualissue") and "answerissue" in s and not demotitle:
            offered[11] -= 1.25
        if not demotitle and "questiontitle" in t and want < 0:
            offered[7] += 1.0
        if seller >= demo and "wantdemo" not in c and "show" in c and not demotitle:
            offered[11] -= 0.95
            if price >= 0 and customer < 0:
                offered[7] += 0.95
    if assist < 0 and not present(c, "action repro supportfile") and not request and not booked:
        if "usage" in c and "answerissue" not in s and not present(a, "ifile issued"):
            askinfo[7] += 0.65
        if (
            "usage" in c
            and present(a, "function install account version")
            and not present(a, "fault repro issued ifile")
            and "answerissue" not in s
        ):
            askinfo[7] += 0.55
        if "questiontitle" in t and "usage" in c and not present(a, "invoicefile ifile"):
            askinfo[7] += 0.55
        if (
            not present(c, "receiptreq pofile orders")
            and (present(c, "contractq personal") or "nothanks" in c)
            and not present(c, "actualissue")
        ):
            askinfo[7] += 0.65
        if "receipt" in d and last("C", "personal contractq askinfo") > max(payment, deal):
            askinfo[7] += 0.95
        if "renewal" in d and "nothanks" in c and payment < 0:
            askinfo[7] += 0.85
    if (
        assist >= 0
        and ("answerissue" in s or "helpto" in a)
        and (not anchored or "personal" not in c or "policyanswer" not in s)
    ):
        working[7] -= 1.0
    if "answerissue" in s and "usage" in c and not request:
        working[7] -= 0.7
    if present(t, "service") and not present(a, "moneyask offerbid wantdemo"):
        working[7] -= 0.6
    if "calendar" in s and not present(c, "actualissue"):
        meeting[11] += 1.3
    if (
        "staffOpen" in d
        and (not present(a, "newsletter promo auto"))
        and (not present(t, "renew ext if bid"))
        and (not present(a, "qfile ifile orders"))
    ) and (
        present(s, "askrate askinfo vendor price paymentstep meeting")
        and (not present(s, "fault service"))
    ):
        screen[7] += 1.35
    if "helpto" in a and "vendor" in c and "contractq" in c and not present(a, "qfile ifile repro"):
        screen[7] += 0.6
    return p


TYPES = [
    "version",
    "document",
    "conditions",
    "contact",
    "renew",
    "sales",
    "appt",
    "technical",
]


def clarify(row, anchored=False):
    t = row[0][1]
    seq = row[1:]
    seq[0][1] if seq else set()

    def agg(rs):
        return set().union(*(b for r, b in seq if r in rs))

    def last(rs, tags):
        return max(
            (j for j, (r, b) in enumerate(seq) if r in rs and present(b, tags)),
            default=-1,
        )

    c, s, u = map(agg, ["C", "S", "U"])
    a = t | c | s | u
    d = summarize(row)
    v = np.zeros((len(TYPES), 13))
    version, document, conditions, contact, renew, sales, appt, technical = v
    genuine = "actualissue" in c or "repro" in c or "answerissue" in s
    paid = present(c, "pofile settled paymentproof")
    offer = last("S", "qfile defq")
    last("S", "policyanswer")
    invoice = last("S", "ifile invoicefile")
    issued = max(offer, invoice)
    planned = last("C", "wantdemo") >= 0 and last("CSU", "schedule positive invited") >= 0
    if (
        anchored
        and "answerissue" not in s
        and not present(c, "supportfile")
        and ("policyanswer" in s or "supportq" in c or "releaseq" in t)
    ):
        genuine = False
    if not genuine and not planned:
        # Version eligibility, feature availability and support policies.
        if "releaseq" in c | u and not present(c, "settled pofile") and not present(t, "bid"):
            if (
                "releaseq" in t
                or "policyanswer" in s
                and present(c | u, "policyq supportq")
                and "release" in c | u
            ):
                version[7] += 1.9 if anchored else 1.45
            if "supportq" in c or "releaseq" in t:
                version[7] += 1.0
            if "supportq" in c and "policyanswer" in s and "helpto" in a:
                version[7] += 0.95
        if "usageq" in t and not present(c, "incident") and "bid" not in t:
            version[7] += 1.6
            if "usageq" in c | u:
                version[7] += 0.75
        if "if" in t and present(c, "supportq") and "policyq" in c and "releaseq" in s:
            version[7] += 1.4
        if (
            "if" in t
            and "helpto" in a
            and "personal" in c
            and "policyanswer" in s
            and "policyq" in c
        ):
            version[7] += 1.35
        # Client asks about a contract or eligibility after a sales document.
        if "agreement" in c | u and not present(c, "settled pofile"):
            if "agreement" in t:
                document[7] += 1.35
            if "agreement" in s and last("CSU", "agreement") > issued and not paid:
                document[7] += 1.35
            if last("S", "agreement") > max(0, issued) and not present(t, "askbid"):
                document[7] += 0.75
            if "agreement" in u and "bid" in t:
                document[7] += 1.15
            if "nothanks" in s and "renew" in c:
                document[7] += 0.95
        if (
            "renew" in t
            and "if" not in t
            and not present(s | c, "qfile offerbid invoicefile ifile issuedkey")
            and "release" in s
        ):
            document[7] += 0.95
    # A formal price request takes precedence over an invitation to discuss products.
    if "quote" in d and "renewal" not in d and "if" not in t:
        if (
            "trial" in t
            and "onlyStaff" in d
            and offer < 0
            and "histobtain" in s
            and "needinvoice" in s
        ):
            conditions[10] -= 1.05
        if (
            ("agreement" in c or "contractq" in c)
            and "agreement" in s
            and not present(c, "firmorder")
            and last("S", "agreement") > offer
        ):
            conditions[10] -= 1.15
    if "bid" in t and "if" not in t and "renewask" in c and "upkeep" in c:
        renew[9] += 1.0
    if (
        ("renew" in t or "remind" in t)
        and not present(c, "nothanks decline")
        and "if" not in t
        and invoice < 0
        and offer >= 0
        and not paid
    ):
        if not c and not u:
            renew[9] += 1.8
            renew[7] -= 1.0
        elif "renewask" in s and not present(c, "needinvoice orders settled"):
            renew[9] += 0.75
    if "bid" in t and "renewask" in c and "upkeep" not in c:
        renew[9] += 0.8
    if (
        "renewal" in d
        and "receipt" in d
        and "if" in t
        and not present(t, "bid")
        and not present(c, "policyq verif")
        and "nothanks" not in c
    ):
        renew[7] -= 0.7
    # Is the message genuinely about platform business? Do not boost on a generic signature.
    if (
        not present(a, "han newsletter promo auto")
        and not present(t, "if")
        and (not anchored or not present(t, "bid obtain"))
    ):
        if (
            "staffOpen" in d
            and not present(s, "account actualissue incident")
            and not present(a, "ifile issuedkey")
        ):
            if present(s, "askrate price") and "product" in s and not present(a, "demo qfile"):
                contact[7] += 1.15
            if (
                "askcall" in c
                and not present(a, "show qfile orders")
                and present(s, "meeting invited")
            ):
                contact[7] += 1.25
            if (
                present(s, "ipay")
                and present(s, "askinfo usage")
                and not present(a, "bid orders")
                and not present(t, "renew")
            ):
                contact[7] += 1.25
            if "neworder" in s and "orders" in t and "new" in s:
                contact[10] += 1.25
        if "agreement" in t and "agreement" in c and "policyq" in c and "product" in a:
            contact[7] += 0.75
        if (
            "renew" in c
            and "agreement" in c
            and "agreement" in a
            and present(s, "decline refuse nothanks")
            and not present(a, "qfile ifile")
        ):
            contact[7] += 1.65
    # Overlapping quote and demo requests: last concrete purchase vs latest booking.
    if not present(t, "renew ext if") and not present(c, "nothanks settled"):
        if (
            "buyer" in c
            and "clientq" in c
            and "discuss" in c
            and "show" in s
            and "show" not in c
            and "schedule" not in a
        ):
            sales[10] += 1.45
        if (
            "histobtain" in s
            and "onlyStaff" in d
            and "trial" not in a
            and not present(t, "renew ext if")
        ):
            sales[10] += 1.3
        if (
            (not anchored or "wantdemo" in c or "show" in t)
            and "demo" in d
            and "money" in s
            and "askrate" in c
            and "newqty" in c
            and last("S", "money") > last("CSU", "show")
            and last("S", "money") >= last("CSU", "schedule")
        ):
            sales[10] += 1.3
        if (
            "if" not in t
            and invoice >= 0
            and last("C", "askrate") > invoice
            and "newqty" in c
            and "buyer" in c
        ):
            sales[10] += 1.2
    if (
        "demo" in d
        and "declinedemo" not in c
        and not present(c, "actualissue repro")
        and "helpto" not in a
    ):
        if (
            "wantdemo" in c
            and last("C", "wantdemo") > offer
            and offer >= 0
            and not present(s, "invoicefile ifile")
        ):
            appt[11] += 1.35
            appt[10] -= 0.55
        if (
            (not anchored or present(c, "wantdemo discuss"))
            and "show" in s
            and "schedule" in a
            and "discuss" in s
            and not present(a, "ifile qfile pofile")
            and present(c, "show discuss")
            and not present(s, "talkoffer")
        ):
            appt[11] += 1.05
        if (
            (not anchored or present(c, "wantdemo discuss"))
            and "show" in c
            and "show" in s
            and "schedule" in c
            and "positive" in s
            and "askcall" in s
            and invoice < 0
        ):
            appt[11] += 0.8
        if (
            "show" not in t
            and "talkoffer" in s
            and not present(c, "wantdemo positive discuss")
            and "usage" in c
        ):
            appt[7] += 0.65
    if "answerissue" in s and not present(a, "qfile ifile"):
        technical[7] -= 1.1
    if (
        present(c, "needinvoice")
        and not present(c, "supportq")
        and not present(s, "renewask")
        and not present(t, "if")
    ):
        technical[7] -= 0.85
    if (
        "helpto" in a
        and "trial" in t
        and not present(c, "verif askrate")
        and not present(a, "qfile show")
    ):
        technical[7] -= 0.75
    return v


def end_state(row):
    t = row[0][1]
    seq = row[1:]

    def agg(rs):
        return set().union(*(b for r, b in seq if r in rs))

    def last(rs, tags):
        return max(
            (j for j, (r, b) in enumerate(seq) if r in rs and present(b, tags)),
            default=-1,
        )

    c, s, u = map(agg, ["C", "S", "U"])
    a = t | s | u | c
    show = last("CSU", "show")
    offer = last("S", "qfile defq")
    invoice = last("S", "ifile invoicefile")
    cost = last("C", "askrate moneyask")
    q = last("C", "obtain askbid")
    max(offer, invoice)
    wanted = last("C", "wantdemo")
    last("C", "settled paymentproof pofile")
    ready = present(c, "buyer intentbuy")
    genuine = (
        present(c, "actualissue repro supportfile")
        and not ("personal" in c and "policyanswer" in s)
        or "answerissue" in s
    )
    answered = present(c, "askinfo verif policyq") and ("policyanswer" in s or "releaseq" in s)
    staff = bool(s and seq[0][0] == "S")
    e = np.zeros((5, 13))
    current, delivery, redirect, fresh, accounting = e
    if not genuine and not present(c, "settled pofile") and (show < 0 or wanted < 0):
        # A technical noun alone does not establish a failure.
        if (
            not present(t, "bid")
            and "releaseq" in c | u
            and ("policyq" in c | u or "supportq" in c)
            and ("release" in s)
        ) and (not present(a, "ifile qfile") or "helpto" in a):
            current[7] += 1.25
        if (
            answered
            and (present(c, "personal supportq") or present(t, "releaseq usageq"))
            and "if" in t
        ):
            current[7] += 1.0
        if (
            "release" in c
            and "releaseq" in c
            and "helpto" in a
            and present(c, "verif")
            and "answerissue" not in s
            and not present(t, "renew if")
        ):
            current[7] += 0.7
        if (
            show < 0
            and q < 0
            and offer < 0
            and invoice < 0
            and cost >= 0
            and not present(c, "needinvoice firmorder buyer")
            and "trial" in s
        ):
            current[7] += 0.65
        if (
            "if" not in t
            and "show" not in t
            and not c
            and not u
            and "trial" in t
            and "qfile" in s
            and "histobtain" not in s
        ):
            current[7] += 0.8
    # A real invoice/confirmation after pricing is evidence for billing. A new question after
    # a document is separate.
    if (
        "issuedkey" in s
        and (present(s, "if invoicefile") or "invoicefile" in c)
        and (not present(c, "supportq personal"))
        and (not ("policyq" in c and "policyanswer" in s))
    ) and max(q, cost) <= last("S", "issuedkey"):
        delivery[10] -= 1.35
        delivery[7] -= 1.25
    if (
        ready
        and "if" not in t
        and "renew" not in t
        and "paymentproof" not in c
        and "askrate" in c
        and last("C", "askrate") > last("S", "issuedkey if") >= 0
        and "newqty" in c
    ):
        delivery[10] += 2.25
    if (
        "if" in t
        and "renew" in t
        and "personal" in c
        and "policyanswer" in s
        and "helpto" in a
        and "supportfile" not in c
    ):
        delivery[7] += 1.55
    if (
        "bid" in t
        and not present(a, "renew ext")
        and "issuedkey" in s
        and not present(c, "obtain askbid")
    ):
        delivery[10] -= 0.95
    # Meeting did not originate from a client's product demonstration request.
    if show >= 0 and "show" not in t and wanted < 0 and not present(c, "askcall discuss"):
        redirect[11] -= 0.9
        if present(t, "questiontitle price") and "askinfo" in c and not genuine:
            redirect[7] += 0.8
    if (
        "show" in c
        and "show" not in t
        and "show" not in s
        and wanted < 0
        and "policyq" in c
        and "askrate" in c
        and q < 0
    ):
        redirect[7] += 1.2
    if (
        wanted >= 0
        and not present(t, "show")
        and "answerissue" in s
        and last("S", "answerissue") > wanted
    ):
        redirect[11] -= 0.8
    if "show" in t and invoice > show and "newqty" in c and cost >= 0 and offer > show:
        redirect[10] += 1.6
        redirect[7] -= 1.0
    if (
        "buyer" in c
        and "askrate" not in c
        and "bid" not in c
        and present(c, "newqty needinvoice")
        and not present(c, "policyq usageq contractq")
    ):
        delivery[7] -= 0.85
    if staff and not present(a, "han auto newsletter promo") and not present(s, "account incident"):
        if "askcall" in c and "meeting" in s and not present(a, "demo bid fault"):
            fresh[7] += 1.25
        if (
            "ipay" in s
            and "askinfo" in s
            and not present(a, "qfile ifile orders")
            and not present(t, "if renew")
        ):
            fresh[7] += 1.65
        if present(s, "histobtain") and not present(t, "trial renew if") and not c and not u:
            fresh[10] += 1.3
    # Quoted renewal reminders have an embedded non-renewal statement even before a customer
    # answers.
    if ("renew" in t and "qfile" in s and (invoice < 0) and (not present(c, "nothanks"))) and (
        "buyer" in c and "renew" in c and ("needinvoice" not in c)
    ):
        accounting[9] -= 0.75
    if "renew" in t and "bid" in t and "submitq" in t and not present(s, "qfile ifile"):
        accounting[10] += 0.55
    if (
        "renew" not in t
        and "qfile" in s
        and "renewask" in s
        and "histobtain" not in s
        and not c
        and not present(t, "askbid")
        and "upkeep" in s
    ):
        accounting[9] += 0.95
    if (
        "bid" in t
        and not present(a, "ifile qfile")
        and not present(a, "key product")
        and not s
        and present(c, "price")
        and "newqty" not in c
    ):
        accounting[10] -= 1.45
    return e


def all_cues(row):
    return np.vstack([cues(row, True), clarify(row, True), end_state(row)])


def guard(row):
    t = row[0][1]
    seq = row[1:]

    def agg(rs):
        return set().union(*(b for r, b in seq if r in rs))

    def last(rs, tags):
        return max(
            (j for j, (r, b) in enumerate(seq) if r in rs and present(b, tags)),
            default=-1,
        )

    c, s, u = map(agg, ["C", "S", "U"])
    a = t | c | s | u
    g = np.zeros((5, 13))
    billed, renewal, work, contact, appointment = g
    quote = last("S", "qfile defq")
    d = last("S", "docpair despatch")
    demo = last("C", "wantdemo formalask")
    query = last("C", "supportq contractq personal finalquery")
    pay = last("C", "docask checkpay")
    extra = last("C", "docafter salesquestion")
    extension = present(t, "renew ext")
    order = present(c, "docask orderintent settled")
    # Ask to issue or confirm an invoice and actual completion in the same conversation.
    if (
        d >= 0
        and "if" in s
        and (d >= max(quote, demo, query, extra))
        and (d > 0 or order)
        and ("supportq" not in c)
    ) and ("despatch" in s or order):
        billed[10] -= 1.35
        billed[7] -= 1.55
    if (
        pay >= 0
        and pay >= max(query, extra)
        and d >= 0
        and order
        and not present(c, "supportq personal")
    ):
        billed[7] -= 0.8
        billed[10] -= 0.85
    if (
        "orderintent" in c
        and "orderintent" in t
        and not present(c, "askbid obtain wantdemo")
        and present(c, "buyer")
        and not present(t, "if")
    ):
        billed[7] -= 0.9
    # Confirmed renewal reminder, only when no additional quote request supersedes it.
    if (
        "whenrenew" in s
        and "bid" in t
        and not present(t, "askbid new")
        and not present(c, "docafter")
        and not present(s, "ifile")
    ):
        renewal[9] += 1.15
    if (
        "whenrenew" in c
        and "if" not in t
        and "ifile" not in s
        and not present(c, "nothanks")
        and not present(t, "renew")
        and "bid" in t
    ):
        renewal[10] -= 0.5
    if (
        "whenrenew" in c
        and "docask" in c
        and extension
        and not present(c, "supportq")
        and not present(c, "personal")
    ):
        renewal[7] -= 0.9
    # Asking for an installation action is different from asking whether one is needed.
    if (
        "requestupdate" in c
        and not present(c, "finalquery supportq contractq")
        and not present(t, "if")
    ):
        work[7] -= 0.95
    if (
        "requestupdate" in s
        and "releaseq" in t
        and not present(c, "supportq policyq")
        and not present(t, "if")
    ):
        work[7] -= 1.2
    if (
        "histobtain" in s
        and not present(t, "bid askbid")
        and not present(a, "pricing price askrate qfile newqty")
        and present(a, "setup ent")
    ):
        work[10] -= 1.4
    if (
        "helpto" in a
        and not present(a, "usageq supportq policyanswer")
        and not present(c, "askrate obtain")
        and not present(s, "askcall pricing price")
        and not present(t, "if")
    ):
        work[7] -= 0.55
    # Business questions in otherwise terse service replies.
    if s and seq[0][0] == "S" and not present(a, "account promo newsletter han auto"):
        if (
            "askcall" in c
            and present(s, "invited confirmed")
            and not present(a, "show bid incident")
        ):
            contact[7] += 1.15
        if (
            "if" in t
            and "ifile" not in a
            and "ipay" in s
            and "ratequestion" in s
            and not present(a, "docpair qfile invoicefile")
        ):
            contact[7] += 1.25
    if (
        "show" not in t
        and demo >= 0
        and "helpto" not in a
        and "available" in c
        and "available" in s
        and "formalask" in c
        and "positive" in s
        and not present(a, "docpair")
    ):
        appointment[11] += 1.0
    if (
        "show" not in t
        and "trialask" in t
        and "ratequestion" in c
        and "trialask" in c
        and "askcall" not in c
        and not present(s, "invited")
    ):
        appointment[11] -= 0.75
    return g


def evidence(row):
    return np.vstack([all_cues(row), guard(row)])
