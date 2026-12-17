"""Customer action and current-message cues."""

import re

import numpy as np

from .settings import FLAGS
from .text import messages

TOKENS = {
    "quote": r"\b(?:quotation|quotations|quote|quotes|estimate|rfq|proposal|bid|proforma)\b|报价",
    "price": (
        r"\b(?:pric(?:e|es|ing)|costs?|fees?|rates?|budget|discount|commercial offer|"
        r"how much)\b|价格|费用"
    ),
    "invoice": r"\b(?:invoic\w*|receipts?|pro.forma|bill(?:s|ing)?|tax number)\b|发票",
    "money": (
        r"\b(?:pay(?:ing|ment|ments|able)?|paid|remittance|wire|transfer|credit card|"
        r"bank details|bank account|accounts payable|billing|transaction|refund)\b|"
        r"付款|支付"
    ),
    "order": (
        r"\b(?:purchase order|order form|p[.]?o[.]?|process (?:our|the|my) order|place "
        r"(?:an |the )?order|wish to renew|will renew|renew (?:the|our|my)|go ahead|"
        r"move forward|proceed|approved)\b|下单"
    ),
    "acquire": r"\b(?:purchase|purchasing|acquir\w*|buy\w*|order|subscribe|obtain)\b|购买",
    "renew": (
        r"\b(?:renew\w*|maintenance|exten(?:d|sion)|expiry|expir\w*|another year|"
        r"continu\w* (?:our |the )?(?:subscription|license))\b|续费"
    ),
    "extra": (
        r"\b(?:extra|add\w*|another|new|increase|more|one more)\b.{0,35}\b(?:users?|"
        r"licen[cs]es?|seats?|copies|workstations?|subscriptions?)\b|\b(?:users?|"
        r"licen[cs]es?|seats?)\b.{0,20}\b(?:additional|more)\b|增购|加购"
    ),
    "existing": (
        r"\b(?:already|existing|current|used to|previously|purchased|last year|"
        r"original|annual|previous|currently|activated)\b|已有|之前"
    ),
    "interest": (
        r"\b(?:interested|considering|looking|would like|wish|intend|planning|we need|"
        r"i need|my team|want|evaluat\w*)\b|有意|想要"
    ),
    "items": (
        r"\b(?:one|two|three|num|single|multiple|additional|extra|another|a few|"
        r"several)\b.{0,30}(?:seats?|licen[cs]es?|users?|copies)"
    ),
    "install": (
        r"\b(?:install\w*|upgrade|port|deploy\w*|download|operating system|database|"
        r"browser|activation|setting|workstation|registration|server|sql|virtual|"
        r"admin\w*|password|log.?in|access)\b"
    ),
    "app": (
        r"\b(?:desktop|enterprise|web(?:site)?|portal|client|viewer|server|laptop|"
        r"computer|software|pc|device)\b"
    ),
    "fault": (
        r"\b(?:unable|not work\w*|can.?t|cannot|errors?|problem|fail\w*|bug|issue|"
        r"crash\w*|missing|troubleshoot\w*|invalid|not able|corrupt\w*|will not|"
        r"doesn.?t|not open\w*|difficult\w*|unexpected|stuck|malfunction\w*)\b|报错|异常"
    ),
    "support": (
        r"\b(?:help|assist\w*|guidance|support|advice|steps|instructions?|clarif\w*|"
        r"how (?:do|can|to)|resolve|solution|fix|explain)\b"
    ),
    "general": (
        r"\b(?:features?|requirements?|compatib\w*|terms?|agreement|policy|version|"
        r"capabilit\w*|validity|latest|options?|procedure|questions?|clarif\w*|advise|"
        r"difference|confirm whether|supported|security|evaluation|process|"
        r"possib\w*)\b|咨询"
    ),
    "demo": r"\b(?:demo\w*|walk.?through|presentation|showcase|overview session|show us)\b|演示",
    "trial": r"\b(?:free|trial|testing|evaluat\w*)\b|试用",
    "training": (
        r"\b(?:train\w*|tutorial|teach|lesson|workshop|session|orientation|"
        r"introduct\w*)\b|培训"
    ),
    "meet": (
        r"\b(?:invite\w*|availab\w*|schedule\w*|arrange\w*|meeting|tomorrow|calendar|"
        r"convenient|call|time zone|zoom|discuss|set up a time)\b|预约"
    ),
    "confirm": (
        r"\b(?:confirm|verif\w*|wish to know|would like to know|want to know|can you "
        r"tell|let (?:me|us) know|more information|question|whether|would it be "
        r"possible|wondering|is there|could you please advise)\b"
    ),
    "please": (
        r"\b(?:kindly|please|could|would|can you|provide|send|require|request|need|"
        r"want|get|obtain|share|give)\b"
    ),
    "thanks": r"\b(?:thanks|thank you|appreciate|many thanks|grateful)\b",
    "change": (
        r"\b(?:change|modify|updat\w*|correction|correct|revis\w*|mistake|wrong|"
        r"instead|replace|amend\w*)\b"
    ),
    "decline": (
        r"\b(?:cancel\w*|discontinu\w*|no (?:longer|need)|won.?t|declin\w*|not(?: "
        r"be)?)\b.{0,48}\b(?:continu\w*|extend\w*|renew\w*|using|purchas\w*|need\w*|"
        r"interested|going to|require\w*)|不再续"
    ),
    "past": r"\b(?:herewith|sent|attached|enclosed|received|provided|forwarded|previous|earlier)\b",
}


PATTERNS = {k: re.compile(v) for k, v in TOKENS.items()}


TAGS = [
    "file",
    "pdf",
    "pofile",
    "ifile",
    "qfile",
    "supportfile",
    "calendar",
    "contract",
    "sheet",
]


REQUEST = (
    r"(?:please|kindly|send|quote|give|would|could|can|need|request|advise|provide|"
    r"like to|want|mind|share|looking for|require|interested)"
)
WANTS = {
    k: re.compile(REQUEST + r".{0,84}?(?:" + TOKENS[k] + r")")
    for k in ["quote", "price", "invoice", "demo", "training"]
}


LABELS = (
    [f"{prefix}_{key}" for prefix in ("topic", "body") for key in TOKENS]
    + ["want_" + k for k in WANTS]
    + TAGS
    + ["preview", "blank", "brief", "long", "reply"]
)


def evidence(c, d):
    loc = slice(None)
    cols = dict(zip(LABELS, d["x"][loc].T, strict=True))
    body = {k[5:]: v for k, v in cols.items() if k.startswith("body_")}
    h = dict(zip(FLAGS, d["h"][loc].T, strict=True))
    plain, ask, change = d["brief"][loc].T
    price = cols["want_price"] | cols["want_quote"] | body["price"] | body["quote"]
    bill = body["invoice"] | body["money"] | cols["ifile"] | cols["pofile"] | body["order"]
    demo = body["demo"] | cols["calendar"] | cols["want_demo"]
    know = (body["confirm"] | body["general"] | body["decline"]) & ~(
        bill | price | demo | body["fault"]
    )
    tech = body["fault"] | cols["supportfile"] | (body["install"] & body["support"])
    cues = np.stack(
        [
            tech,
            tech,
            tech,
            tech,
            tech,
            bill,
            bill,
            know,
            body["trial"],
            price,
            price,
            demo,
        ],
        axis=1,
    )
    i = np.arange(len(c))
    extra = cols["body_extra"]
    renewal = body["renew"]
    ext = (c == 5) | (c == 9)
    new = (c == 6) | (c == 10)
    match = (~ext | ~extra) & (~new | ~renewal | extra)
    transaction = ext | new
    specific = cues[i, c] & match & ~(plain & ~(bill | demo | tech))
    strong = specific & (
        ~transaction
        | ((ext & renewal) | (new & extra) | ask | cols["ifile"] | cols["pofile"] | body["money"])
    )
    soft = specific | ((ask | change) & ~plain & ~(h["empty"] | h["preview"]))
    return dict(
        specific=specific,
        strong=strong,
        soft=soft,
        thanks=plain,
        price=price,
        bill=bill,
        demo=demo,
        know=know,
        tech=tech,
        match=match,
        ask=ask,
        change=change,
    )


def encode(ll):
    title, posts = messages(ll)
    assert len(posts) == 1 and posts[0][0] == "C"
    _, body, ft, mode = posts[0]
    lead = body[:1200]
    output = (
        [bool(t.search(s)) for s in (title, lead) for t in PATTERNS.values()]
        + [bool(t.search(lead)) for t in WANTS.values()]
        + [t in ft for t in TAGS]
    )
    return output + [
        mode == "preview",
        not lead,
        len(lead) < 72,
        len(body) > 700,
        bool(re.search(r"^(?:(?:re|fw|转发|回复)\W)", title)),
    ]


def production(views):
    return np.array([encode(v) for v in views], dtype=bool)
