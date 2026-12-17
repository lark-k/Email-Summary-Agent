"""Feature extraction from redacted customer mail, attachment types and routing cues."""

import re
import unicodedata

import numpy as np
from sklearn.feature_extraction import FeatureHasher
from sklearn.feature_extraction.text import HashingVectorizer
from sklearn.preprocessing import normalize


def tidy(text):
    s = unicodedata.normalize("NFKC", text).lower()
    s = re.sub(r"\b(?:re|fw|fwd)\s*:\s*", " ", s)
    s = re.sub(r"\b(?:[a-z]*\d){4,}[a-z\d]*\b", " id ", s)
    return " ".join(re.sub(r"\b\d+(?:[./-]\d+)*\b", " num ", s).split())


def views(d):
    s, o = tidy(d["subject"]), tidy(d["opening"])
    replies = list(map(tidy, d["replies"]))
    r = " ".join(replies)
    return {
        "s": s,
        "o": o,
        "r": r,
        "l": replies[-1] if replies else o,
        "a": " ".join([s, s, o, r]),
        "b": " ".join([s, s, o]),
        "plain": " ".join([d["subject"], d["opening"], *d["replies"]]),
    }


def vector(rows, k, kind):
    params = {"w": ("word", (1, 2)), "c": ("char_wb", (3, 5)), "p": ("word", (2, 3))}
    analyzer, order = params[kind]
    v = HashingVectorizer(
        analyzer=analyzer,
        ngram_range=order,
        n_features=2**20,
        alternate_sign=False,
        norm=None,
        dtype=np.float32,
    )
    x = v.transform(row[k] for row in rows)
    x.data = 1 + np.log(x.data)
    return x


PATTERNS = {
    "desktop": r"desktop|standalone|workstation|windows|mac os|laptop|pc\b|computer|桌面",
    "enterprise": (
        r"enterprise|server|sql\b|database|deployment|citrix|multi.user|portal|on.prem|"
        r"企业版"
    ),
    "admin": (
        r"\badmin\b|administ\w* console|permission|user management|active directory|"
        r"sign.in|log.?in|sso\b|管理员"
    ),
    "app": r"android|ios\b|mobile|iphone|ipad|play store|app store|移动端",
    "edition": r"edition|version|release|latest|patch|build|版本",
    "activate": r"activat|registration|serial number|product key|激活",
    "reset": r"reset|deactivat|release.{0,8}seat|unbind|transfer|replacement|重置",
    "trouble": (
        r"error|problem|crash|issue|fail|not work|can.?t|unable|cannot|trouble|missing|"
        r"doesn.?t|help|support|报错"
    ),
    "document": (
        r"open|load|sequence|submission|document|file|pdf|import|validation|display|"
        r"backbone|publish|xml"
    ),
    "install": r"install|upgrade|download|set.?up|配置|安装",
    "system": r"\bectd\b|ectdviewer|rosetta|viewer|phoenix|药品",
    "service": (
        r"service|integration|api\b|configuration|network|connection|application|"
        r"functionality|access"
    ),
    "artifact": (
        r"screenshot|screen shot|log file|log\.|debug|investigat|reproduce|resolve|"
        r"solution|workaround|troubleshoot"
    ),
    "invoice": r"invoic|pro.?forma|\bbill\b|发票",
    "quote": r"quot(?:e|ation|ing)|estimate|proposal|报价",
    "cost": r"cost|pric|how much|discount|fee\b|amount|rate\b|budget|费用",
    "renew": r"renew|extend|extension|another year|new term|next year|续[约期费]",
    "reminder": r"remind|expir|expire|cease|upcoming|due date|maintenan|past due|limited time",
    "new": r"\bnew\b|additional|first time|initial|extra|more seats|新购",
    "order": r"purchas|procure|order|p\.?o\.?\b|buy|订购",
    "paid": r"payment|paid|remit|transaction|receipt|bank|wire|check\b|付款",
    "tax": r"tax|w-?9\b|vat\b|vendor|accounting|finance|billing|address|registration form|onboard",
    "contract": r"contract|agreement|term|condition|sign(?:ed|ature)?\b|eula\b",
    "license": r"licen[cs]|subscription|seat|entitlement|许可",
    "trial": r"trial|evaluat|temporary|test(?:ing)? licen|试用",
    "demo": r"demo\b|demonstrat|walk.through|presentation|showcase|演示",
    "meet": (
        r"meeting|teams\b|zoom|call\b|screen.?share|schedule|calendar|time zone|"
        r"availability|available time"
    ),
    "info": (
        r"interested|inquir|information|question|clarif|policy|details|learn more|know|"
        r"features?|please advise|咨询"
    ),
    "ask": r"\?|could|can you|would|kindly|please|request|how|what|who|where|when|why|能否",
    "attach": r"attach|enclos|please find|here is|here are|附件",
    "deliver": (
        r"thank.{0,60}(purchas|choosing|order|payment|renew)|attached.{0,30}(invoice|"
        r"quotation|quote)|here.{0,18}(key|invoice)|please find"
    ),
    "action": (
        r"requires?.{0,18}action|delay|late fee|handling|overdue|automatic.{0,20}renew|"
        r"stipulated"
    ),
    "key": r"licen[cs]e (key|code|file)|key\b|activation code|activa.t?ion link",
    "decline": r"do not|no longer|not.{0,15}renew|cancel|discontinue|stop|declin|not interested",
    "follow": r"follow.?up|confirm|received|status|update|waiting|again|thanks|thank you",
    "ad": (
        r"unsubscribe|webinar|newsletter|view.{0,8}browser|register now|sponsor|"
        r"promotion|special offer|invite|subscribe|opt.out"
    ),
    "auto": (
        r"automatic reply|auto.reply|out of office|undeliver|no.?reply|mailer.daemon|"
        r"notification|delivery status"
    ),
}


R = {k: re.compile(v, re.I) for k, v in PATTERNS.items()}


def tags(t):
    return {k for k, rex in R.items() if rex.search(t)}


def signals(d):
    s, o, r = map(tags, [d["subject"], d["opening"], " ".join(d["replies"])])
    replies = list(map(tags, d["replies"]))
    last = replies[-1] if replies else set()
    fields = {
        "s": s,
        "o": o,
        "r": r,
        "all": s | o | r,
        "last": last,
        "first": replies[0] if replies else set(),
    }
    n = len(replies)
    base = {k + "_" + t for k, v in fields.items() for t in v}
    base.update(["turn" + str(min(n, 4)), "active" if n else "silent"])
    more = set(base)
    for key in (
        "invoice",
        "quote",
        "renew",
        "new",
        "order",
        "demo",
        "meet",
        "enterprise",
        "trouble",
        "reminder",
        "key",
        "cost",
    ):
        if key in fields["all"]:
            more.update(key + "_" + t for t in fields["all"])
        if key in s | o:
            more.update(key + "_then_" + t for t in r - (s | o))
    for k in fields["all"]:
        pos = [i for i, v in enumerate([s | o, *replies]) if k in v]
        more.update([k + "beg" + str(min(2, pos[0])), k + "end" + str(min(2, n - pos[-1]))])
    return base, more


EVENTS = {
    "INV": r"\binvoic\w*|pro.?forma|tax receipt|发票",
    "QUO": r"\bquot(?:e|es|ation|ations|ing)\b|proposal|报价",
    "COST": r"\bprice|pricing|\bcost\b|how much|discount",
    "EXT": r"renew|exten(?:d|sion)|next (?:term|year)|续费",
    "NEW": (
        r"\bnew (?:user|licen|purchase|subscription)|additional (?:user|licen|seat)|"
        r"initial purchase|first.time|新购"
    ),
    "NEG": (
        r"(?:(?:not|never|won.t|no longer|don.t|declin|discontinu|cancel|stop).{0,"
        r"48}(?:renew|need|extend|using|licen)|(?:renew|licen).{0,32}(?:cancel|not "
        r"needed|unnecessary)|not interested|no need|no plans to|no requirement|not "
        r"required)"
    ),
    "DEMO": r"\bdemo\b|demonstrat|walk.?through|演示",
    "MEET": (
        r"meeting|availability|available.{0,20}(?:time|call)|zoom\b|teams (?:link|"
        r"call)|time zone|schedule|calendar"
    ),
    "BUG": (
        r"\berror|issue|problem|troubleshoot|fail|crash|unable|not (?:open|work|load)|"
        r"screenshot|log file|bug\b|doesn.t work|resolve|报错"
    ),
    "TECH": r"\bsequence|xml\b|backbone|validation|log file|screen.?shot|\.log|crash|pdf|reproduce",
    "ENT": (
        r"\bserver\b|enterprise|phoenix|apps support|support admin|citrix|admin "
        r"(?:portal|console)|\bsql\b|sso\b|企业版"
    ),
    "DESK": r"desktop|workstation|windows|computer|laptop|standalone|macos|桌面",
    "PROD": r"rosetta|ectd|phoenix|viewer",
    "PO": r"\bpo\b|purchase order|procurement",
    "SEND": r"attach|enclos|please find|issued|here is|please see",
    "KEY": r"download link|activat.{1,24}key|license key|your key|version.{1,18}download",
    "PAY": r"payment|credit card|tax|paid|bank|remittance",
    "LATE": r"past due|late (?:fee|charge|payment)|overdue|delay.{0,30}payment|handling charges",
    "BUY": r"order|purchas|acquir|\bbuy\b",
    "TRIAL": r"\btrial\b|evaluat|temporary access|试用",
    "FORM": (
        r"valid (?:for|until)|terms and conditions|quotation number|quote number|"
        r"attached.{0,20}(?:quote|quotation)|(?:quote|quotation).{0,15}attached"
    ),
    "GIVE": (
        r"(?:please find|here is|attach|enclos).{0,90}invoice|invoice.{0,30}(?:attach|"
        r"enclos)|past due|invoice number|invoice #"
    ),
    "INSTALL": r"install|administrative privileges|latest version|update the software",
    "THANK": r"thank.{0,50}(?:your|the) (?:purchase|payment|order)|thank.{0,30}choosing",
    "BOOK": (
        r"meeting link|teams meeting|demo.{0,35}(?:schedul|link|time|meeting)|"
        r"(?:arrange|schedul\w*|book|conduct|provide).{0,35}demo"
    ),
    "PR": r"promot|unsubscribe|newsletter|limited time|email preferences|webinar|marketing",
}


RX = {k: re.compile(v) for k, v in EVENTS.items()}


def extract(t):
    return {k for k, rx in RX.items() if rx.search(tidy(t))}


def trace(doc):
    return [extract(x) for x in [doc["subject"], doc["opening"], *doc["replies"]]]


def decisions(tr):
    s, o, *replies = map(set, tr)
    r = set().union(*replies)
    first = s | o
    all_tags = first | r

    def last(*args):
        return max([i for i, t in enumerate(replies) if set(args) <= t], default=-1)

    effects = np.zeros((6, 13))
    stage, decline, problem, meeting, offer, info = effects
    renewal = "EXT" in s
    if renewal and "NEW" in r and ("INV" in r or "KEY" in r) and "LATE" not in r:
        stage[6] += 1.4
        stage[5] -= 1
    if renewal and "QUO" in s and "FORM" in r and not ("GIVE" in r or "KEY" in r):
        stage[9] += 1.35
        stage[5] -= 0.65
    if "EXT" not in s and "EXT" in r and "GIVE" in r and "NEW" not in s:
        stage[5] += 1
    if renewal and "NEG" in r and "GIVE" not in r and "LATE" not in r:
        decline[7] += 2
        decline[[5, 9]] -= 1
    if "INV" in s and last("TECH", "BUG") > last("GIVE"):
        problem[0] += 2.5
        problem[[5, 6]] -= 1.0
    if (
        "PROD" in all_tags
        and "TECH" in all_tags
        and "BUG" in all_tags
        and not ("INV" in first or "QUO" in first)
    ):
        problem[1 if "ENT" in all_tags else 0] += 0.45
    if "DEMO" in all_tags:
        if "BOOK" in r or "DEMO" in s or ("DEMO" in r and "MEET" in r):
            meeting[11] += 1
        elif "MEET" not in r:
            meeting[11] -= 0.55
            meeting[7] += 0.25
    if "QUO" in r and "EXT" not in s and "GIVE" not in r:
        offer[10] += 1.1 if "FORM" in r or "NEW" in r or last("QUO") > last("DEMO") else 0.5
    if "QUO" in s and "EXT" not in s and "GIVE" not in r:
        offer[10] += 0.55
    if "COST" in first and "QUO" not in r and "INV" not in r:
        info[7] += 0.4
    if (
        "PROD" in first
        and "PR" not in all_tags
        and not all_tags.intersection(
            {
                "BUG",
                "TECH",
                "DEMO",
                "INV",
                "QUO",
                "PO",
                "FORM",
                "GIVE",
                "INSTALL",
                "TRIAL",
            }
        )
    ):
        info[7] += 0.6
    return effects


def evidence(doc):
    v = views(doc)
    s, o, r, last = [v[k] for k in "sorl"]
    t = s + " " + o + " " + r
    h = s + " " + o

    def has(p, field=t):
        return bool(re.search(p, field))

    inv = r"\binvoic\w*|pro.?forma|tax receipt|\bbill\b|发票"
    quo = r"\bquot(?:e|es|ation|ations|ing)\b|proposal|estimate\b|报价"
    ext = r"renew|exten(?:d|sion)|next (?:term|year)|续费"
    new = r"\bnew\b|additional|first.time|新购"
    neg = (
        r"(?:not|never|won.t|no longer|don.t|declin|discontinu|cancel|stop).{0,"
        r"60}(?:renew|need|extend|using|licen)|(?:renew|licen).{0,24}(?:cancel|not "
        r"needed|unnecessary)|not interested"
    )
    meet = r"demo\b|demonstrat|walk.?through|演示"
    meet2 = (
        r"meeting|availability|available.{0,20}(?:time|call)|zoom\b|teams (?:link|"
        r"call)|time zone|schedule|calendar"
    )
    issue = (
        r"error|issue|problem|troubleshoot|fail|crash|unable|not (?:open|work|load)|"
        r"screenshot|log file|bug\b|doesn.t work|resolve|报错"
    )
    ent = (
        r"\bserver\b|enterprise|phoenix|apps support|support admin|citrix|admin "
        r"(?:portal|console)|\bsql\b|sso\b|企业版"
    )
    desktop = r"desktop|workstation|windows|computer|laptop|standalone|macos|桌面"
    product = r"rosetta|ectd|phoenix|viewer"
    pricing = r"pric|how much|\bcost|discount"
    po = r"\bpo\b|purchase order|procurement"
    sent = r"attach|enclos|please find|issued|here is|please see"
    install = (
        r"activation|download link|activat.{1,24}key|license key|your key|version.{1,18}download"
    )
    pay = r"payment|credit card|check\b|tax|paid|bank|remittance"
    buy = r"order|purchas|acquir|buy"
    main = [
        has(inv, s) and has(new, s),
        has(inv, s) and has(ext, s),
        has(quo, s) and has(ext, s),
        has(quo, s) and not has(ext, s),
        has(inv, r) and has(sent, r),
        has(quo, r) and has(sent, r),
        has(inv, r) and has(ext, h),
        has(inv, r) and not has(ext, h),
        has(neg, r),
        has(neg, r) and has(ext, s),
        has(quo, r) and not has(inv, r),
        has(quo, t) and not has(ext, t),
        has(quo, t) and not has(inv, t),
        has(quo, r) and has(ext, h),
        has(inv, h) and has(issue, r),
        has(ent, h) and has(issue),
        has(ent) and has(issue),
        has(meet, h),
        has(meet, r),
        has(meet2, r) and has(meet),
        has(pricing) and not has(quo),
        has(install, r) and has(buy, t),
        has(install, r) and has(ext, s),
        has(install, o) and has(buy, o),
        has(install, o) and has(ext, s),
        has(install, o) and has(new, s),
        has(inv, r) and has(pay, r),
        has(quo, s) and not r,
        has(quo, s) and has(inv, r),
        has(ext, s) and has(inv, r) and has(pay, r),
        has(ext, s) and has(quo, s) and not has(inv, r),
        has(inv, o) and has(buy, o) and not has(ext, s),
        has(product) and has(pricing),
        has(product) and has(issue),
        has(product) and has(quo),
        has(product) and has(meet),
        has(product) and has(ent),
        has(product) and has(inv),
        has(product) and not has(r"renew|quot|invoic|demo\b|enterprise|error|issue|order"),
        has(r"activation|reset|password|transfer|release", s),
        has(r"trial", s),
    ]
    narrow = [
        has(p, a)
        for p in (
            inv,
            quo,
            ext,
            new,
            meet,
            meet2,
            issue,
            ent,
            desktop,
            product,
            pricing,
            po,
            sent,
            install,
            pay,
            buy,
            neg,
        )
        for a in (s, o, r, last)
    ]
    z = np.zeros(13)
    if has(inv, s):
        if has(ext, s):
            z[5] += 1.9
            z[6] -= 1
        elif has(new, s):
            z[6] += 1.8
            z[5] -= 1
    if has(ext, s) and (has(quo, s) or "reminder" in s):
        if has(inv, r):
            z[5] += 2.2
            z[6] -= 1
        elif has(neg, r):
            z[7] += 2
        elif not r or has(quo, r):
            z[9] += 1.8
    if has(inv, r) and has(sent, r) and not has(ext, h):
        z[6] += 1
    if has(quo, t) and not has(ext, t) and not has(inv, r):
        z[10] += 1.1 + 0.5 * has(quo, r)
    if has(meet) and (has(product) or has(meet2)):
        z[11] += 1.3 + 0.65 * has(meet2, r)
    if has(ent) and (has(issue) or has(r"log.?in|admin|upgrad|installation|apps support")):
        z[1] += 1.1
    if has(issue, r) and not has(ent) and has(product):
        z[0] += 0.8
    if has(product):
        z[12] -= 1.0
    return np.asarray([2 * bool(x) for x in main] + list(map(int, narrow)), dtype="f"), z


def encode_x(docs):
    vv = list(map(views, docs))
    # Input contains only the subject and the body of that first external post.
    x = {
        key: normalize(vector(vv, key[0], key[1]))
        for key in ["aw", "ac", "ap", "sw", "sc", "ow", "oc"]
    }
    h = FeatureHasher(n_features=2**17, input_type="string", alternate_sign=False, dtype=np.float32)
    for name, values in zip(
        ["cue", "flow"], zip(*(signals(d) for d in docs), strict=True), strict=True
    ):
        x[name] = normalize(h.transform(sorted(v) for v in values))
    facts, bonus = map(np.stack, zip(*(evidence(d) for d in docs), strict=True))
    changes = np.stack([decisions(trace(d)) for d in docs])
    return x, normalize(facts), bonus, changes


def filesigs(lines):
    tags = set()
    for line in lines:
        t = unicodedata.normalize("NFKC", line).strip().lower()
        if len(t) > 160 or not re.search(r"\.(pdf|docx?|xlsx?|ics|zip|log|png|jpe?g|txt)>?$", t):
            continue
        tags.add("file")
        if ".pdf" in t:
            tags.add("pdf")
        if ".ics" in t:
            tags.add("calendar")
        if re.search(r"(?:-|\s|_)q\b|quot(?:e|ation)", t) and ".pdf" in t:
            tags.add("qfile")
        if re.search(r"[-_]q[-_].*(?:\dy|\dm|year|month)", t):
            tags.add("period")
        if re.search(r"\binvoic|[a-z]{3,}\d{3,}__\d{6,}|^[a-z]{3,}\d{3,}\.pdf$", t):
            tags.add("ifile")
        if re.search(r"agree|contract|eula|license|\.docx?$", t):
            tags.add("contract")
        if re.search(r"purchase|\bpo[- _]?\d", t):
            tags.add("pofile")
        if re.search(r"\.(zip|log|png|jpg|jpeg)$", t):
            tags.add("supportfile")
        if re.search(r"\.xlsx?$", t):
            tags.add("sheet")
    return tags


def messages(doc):
    return tidy(doc["subject"]), [
        (
            "C",
            tidy(doc.get("body", doc["opening"])[:4500]),
            set(doc.get("attachments", [])),
            doc.get("mode", "expanded"),
        )
    ]
