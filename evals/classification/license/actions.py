"""Request and transaction features, extracted from sanitized text only."""

import re
from functools import lru_cache
from itertools import combinations

from . import review

PATTERNS = {
    "renew": r"\brenew\w*|extend.{0,18}(?:licens|subscr)|续期|续订",
    "send": (
        r"thank you for (?:your |the )?renewal|renewal license (?:details|information)|"
        r"renewed license|we have (?:now )?(?:renewed|extended)|has been renewed|"
        r"续期成功"
    ),
    "details": (
        r"license (?:details|information).{0,75}(?:invoice|sent|email|end.user)|"
        r"(?:sent|email\w*).{0,65}(?:end.user|license details)"
    ),
    "guide": (
        r"before activat|only be (?:used|activated) once|latest (?:software )?version|"
        r"end.user.{0,30}instal|installation instructions"
    ),
    "remind": (
        r"due for renewal|renewal reminder|renewal notice|not renewed|renewal "
        r"notification|即将到期"
    ),
    "order": r"\bp\.?o\.?\b|\bpurchase orders?\b|order confirmation|procure|订单",
    "go": (
        r"\brenew\b|proceed|go ahead|wish to|will (?:be renewing|continue)|continue "
        r"with|please extend|confirm.{0,28}renew|需要续"
    ),
    "refuse": (
        r"not .{0,32}(?:renew|proceed|continu|need)|no longer (?:want|need)|cancel|"
        r"decided against|discontinu|不再续"
    ),
    "bill": r"\binvoic\w*|billing|pro.?forma|发票",
    "pay": (
        r"\b(?:paid|payment|paying|pay|bank|remittance|accounting|finance|payment|"
        r"payable|balance)\b|付款|支付"
    ),
    "billask": (
        r"(?:send|issue|pay|receive\w*|request|need|attach|provide|forwar\w*|proce\w*|"
        r"copy of).{0,38}invoic|invoice.{0,45}(?:pay|number|send|process|correct|"
        r"forward|attach|update)|开票"
    ),
    "change": (
        r"(?:new|wrong|chang\w*|correct\w*|updat\w*|resend|miss\w*|amend\w*|"
        r"revis\w*).{0,45}(?:invoic|billing|address|quot)|\bvat\b|tax |vendor|overdue|"
        r"outstanding|unpaid"
    ),
    "price": r"\b(?:quot\w*|pric\w*|costs?|discount\w*|budget|proposal|estimat\w*)\b|报价|价格",
    "priceask": (
        r"(?:provide|need|send|ask|give|request|have|formal|obtain|update|new|possible|"
        r"please).{0,45}(?:quot|pric|cost|discount)|(?:quot\w*|pricing).{0,"
        r"35}(?:request|revis|correct|price)"
    ),
    "list": (
        r"cost per|price per|per (?:user|device|seat|year)|volume discount|pricing "
        r"(?:is|details)|discount.{0,55}license"
    ),
    "trial": (
        r"evaluat\w*|\btrial\w*|\btest(?:ing)? (?:the |your )?(?:software|product|"
        r"license|server)|试用"
    ),
    "tryask": (
        r"(?:need|wish|want|use|request|extend|like|try|interested|allow|access|"
        r"additional|obtain|more time|possible).{0,55}(?:trial|evaluat|test\b)|"
        r"(?:trial|evaluat\w*).{0,32}(?:request|extend|test|period|expir|agreement)"
    ),
    "trygive": (
        r"thank you for trying|trial (?:license )?(?:details|information|serial|key)|"
        r"evaluation agreement|(?:granted|extended|provided|issued).{0,"
        r"45}(?:evaluation|trial)"
    ),
    "new": (
        r"thank you for (?:your |the )?purchase|new license and invoice|additional "
        r"licenses?|purchase.{0,25}licenses?|buy.{0,25}license"
    ),
    "invalid": (
        r"invalid|error|erroneous|failed|failure|not (?:accept|recogni|valid|working|"
        r"work|activat)|unable|cannot|could not|problem|trouble|issue with|错误|无法"
    ),
    "activate": r"\b(?:re)?activat\w*|register|registration|serial|license key|激活",
    "error": (
        r"(?:error|invalid|unable|fail|trouble|problem|cannot|could not|not able|not "
        r"working).{0,49}(?:activat|register|serial|key)|(?:activat|serial|key|"
        r"registration).{0,49}(?:error|invalid|fail|problem|not work|not accept|not "
        r"recogni|cannot|issue|unable)|激活失败"
    ),
    "offline": r"off.?line|activation file|离线",
    "reset": r"\breset\w*|\bdeactivat\w*|unbind|unassign|重置",
    "move": (
        r"transfer\w*|migrat\w*|assign\w*|leaving|left (?:the|our)|another (?:pc|"
        r"device|user)|(?:new|different|replac\w*|old|previous|former|another|"
        r"second).{0,18}(?:pc\b|workstation|device|computer|laptop|machine|employee|"
        r"user|colleague)|换机"
    ),
    "occupied": (
        r"already (?:been )?(?:used|in use|activat)|activation limit|reached the "
        r"maximum|exceeded"
    ),
    "done": (
        r"has been (?:successfully )?(?:reset|deactivat)|we have (?:now )?(?:reset|"
        r"deactivat)|available for reactivation|is (?:now )?ready for reactivation"
    ),
    "ask": r"\?|could you|please|need|want|request|assist|help|would like|can you|kindly",
    "account": r"account|password|log.?in|portal|registration link",
}
MATCH = {k: re.compile(p) for k, p in PATTERNS.items()}


@lru_cache(maxsize=24000)
def tag(t):
    txt = review.normalize(t)
    m = {k for k, p in MATCH.items() if p.search(txt)}
    if "remind" in m and "send" not in m and "guide" not in m:
        m -= {"price", "priceask", "refuse"} if "due for renewal" in txt else set()
    if "send" in m or "guide" in m or "details" in m:
        m -= {"bill", "billask", "activate", "invalid", "new"}
    if "list" in m and "price" in m:
        m.add("catalog")
    if "activate" in m and "invalid" in m:
        m.add("fault")
    if ("reset" in m or "move" in m) and "activate" in m:
        m.add("switch")
    return frozenset(m)


def features(row):
    subject = tag(row["subject"])
    turns = [tag(t) for t in [row["opening"], *row["replies"]]]
    first, rest = turns[0], turns[1:]
    initial = first | subject
    replies = set().union(*rest)
    all_t = replies | initial
    target = rest if first & {"send", "guide", "details", "remind", "trygive"} else turns
    ask = set().union(*target)
    request = next((t for t in target if t), frozenset())
    after = next((t for t in reversed(target) if t), frozenset())
    out = {}

    def mark(k, x):
        out[k] = int(bool(x))

    for name, t in [
        ("title", subject),
        ("start", first),
        ("reply", replies),
        ("active", ask),
        ("request", request),
        ("end", after),
    ]:
        for k in [*PATTERNS, "fault", "switch", "catalog"]:
            mark(name + "_" + k, k in t)
    mark("replied", rest)
    mark("long", len(rest) >= 3)
    mark("many", len(rest) >= 6)
    mark("headline_sent", {"renew", "bill"} <= subject)
    mark("headline_reminder", "remind" in subject)
    mark("reminder_first", "remind" in first)
    mark("delivery_first", first & {"send", "details", "guide"})
    mark("delivery_no_response", first & {"send", "details", "guide"} and not rest)
    mark("sent_with_guide", "send" in first and "guide" in first)
    mark("sent_later", "send" in replies)
    mark("detail_not_guide", "details" in replies and "guide" not in replies)
    mark("sale_not_trial", "catalog" in all_t and not all_t & {"tryask", "trygive"})
    mark("trial_just_price", "price" in ask and "tryask" not in ask and "catalog" in ask)
    mark("trial_customer", "tryask" in ask and not ask & {"catalog", "bill", "priceask"})
    mark("new_pc", "move" in ask and not ask & {"price", "bill", "new"})
    mark("technical_only", "error" in ask and not ask & {"price", "bill", "move", "reset"})
    mark("fault_only", "fault" in ask and not ask & {"price", "bill", "move", "reset"})
    mark("offline_no_fault", "offline" in all_t and not ask & {"error", "fault"})
    mark("occupied_reset", "occupied" in ask and ask & {"move", "reset", "done"})
    for k, terms in {
        "money": {"bill", "pay"},
        "finance": {"billask", "change"},
        "bid": {"price", "priceask"},
        "tech": {"error", "fault", "move", "reset", "offline"},
        "decline": {"refuse"},
        "order": {"order", "go"},
        "approve": {"go"},
        "grant": {"send", "details"},
    }.items():
        ok = terms & ask
        mark("renew_" + k, "renew" in all_t and ok)
        mark("notice_" + k, "remind" in initial and ok)
        mark("issued_" + k, "send" in initial and ok)
        mark("request_" + k, "renew" in initial and request & terms)
        mark("last_" + k, "renew" in initial and after & terms)
        mark("reissue_" + k, "send" in replies and ok)
        mark("sent_clean_" + k, "send" in replies and not ok)
        mark(
            "only_" + k, "renew" in initial and ok and not ask & {"send", "details", "go", "order"}
        )
        mark(
            "after_grant_" + k,
            any(
                terms & t and any(a & {"send", "details"} for a in turns[:j])
                for j, t in enumerate(turns)
            ),
        )
    pairs = {
        (name, k, other)
        for name, t in [
            ("title", subject),
            ("open", first),
            ("ask", ask),
            ("reply", replies),
            ("main", request),
            ("tail", after),
        ]
        for k, other in combinations(sorted(t), 2)
    }
    pairs.update(("forward", k, other) for k in initial for other in replies)
    return out, pairs
