"""Additional text indicators for controls only. No label, date or mailbox information."""

import re

from .review import normalize as nt

sent = re.compile(r"(?:[\n\r]+|(?<=[.!?。！？])\s+)")
T = {
    "activate": r"\b(?:re)?activat|激活",
    "key": r"\b(?:serials?|keys?|codes?|register\w*|validation)\b|\[id\]|序列",
    "license": r"licens|授权",
    "fault": (
        r"\b(?:errors?|fail\w*|unable|cannot|could not|unsuccessful|not able|problems?|"
        r"wrong|invalid|not (?:a )?valid|not (?:working|work|activated|activating|"
        r"accepted|recognized|registered|successful|allow\w*|open)|stopped working|"
        r"rejected|not let|difficult\w*|issues?|trouble|denied|incorrect|unrecognized|"
        r"refused|unsuccessful\w*|not getting|no longer works?|keeps? (?:asking|"
        r"showing|prompting)|in use)\b|失败|无法|问题|报错|错误|无效"
    ),
    "error": (
        r"\b(?:errors?|fail\w*|invalid|not (?:a )?valid|not (?:working|work|accepted|"
        r"allow\w*|recognized)|wrong|incorrect|unsuccessful|rejected|refused|unable|"
        r"cannot|not able|could not)\b|失败|无法|报错|错误|无效"
    ),
    "attempt": (
        r"\b(?:trying|tried|attempt\w*|keep\w*|during|when|unable|cannot|while|"
        r"whenever|as soon as)\b"
    ),
    "screen": (
        r"screen ?(?:shot|capture)|\b(?:shows?|says?|message|pop[- ]?up|display\w*|"
        r"prompt\w*|notice|dialog|asks?|asking|keep\w*|recipient|error code)\b|截图"
    ),
    "locked": (
        r"\b(?:already (?:been )?(?:in use|activat\w*|used|registered)|in use|limit "
        r"reached|one activation|activation limit|maximum number|activated once|"
        r"previously activated|exceed\w*)\b"
    ),
    "renew": (
        r"\b(?:renew\w*|extend\w*|extension\w*|annual|next year|discount|invoices?|"
        r"quotes?|prices?|order\w*|bill\w*|payment|purchase\w*)\b"
    ),
    "new": (
        r"\b(?:updat\w*|upgrad\w*|new|renewed|extend\w*|paid|purchased|version\w*|"
        r"release|installed)\b"
    ),
    "install": r"\b(?:install\w*|download\w*|reinstall\w*|setup|uninstall\w*)\b",
    "reset": (
        r"\b(?:reset\w*|deactivat\w*|release (?:the|my|your|this|our) (?:license|key|"
        r"serial)|revoke\w*|unbind\w*)\b|重置"
    ),
    "transfer": (
        r"\b(?:transferr?(?:ed|ing)?|transfers|reassign\w*|migrat\w*|moving (?:the |my "
        r"|our )?(?:licen\w*|to)|replac\w*|leaving|resign\w*|retir\w*|left (?:our|the)|"
        r"new employee|old employee|former employee|former user|previous employee|"
        r"previous user|new colleague)\b|换机|转移"
    ),
    "equip": (
        r"\b(?:new|old|another|same|previous|different|other|replacement|existing|"
        r"replaced|former|newer)\s+(?:devices?|computers?|machines?|users?|laptops?|"
        r"workstations?|pcs?|employees?|colleagues?)\b|\b(?:swapp?\w*|stolen|reimag\w*|"
        r"reformat\w*|damaged|broken|rebuilt|computer crashed)\b"
    ),
    "req": (
        r"\b(?:need\w*|want\w*|would|please|can you|could you|looking|help|possible|"
        r"require\w*|request\w*|assist|how (?:to|do|can))\b"
    ),
    "offline": r"\boff[ -]?line\b|manual activation|activation file|离线",
    "server": (
        r"\b(?:server|firewall|proxy|outage|blocked|unavailable|interruption|network|"
        r"connection|connect|technical (?:issue|problem)|service (?:issue|disruption|"
        r"problem|interruption|unavailable)|access to the internet|internet "
        r"connection)\b|服务器|防火墙"
    ),
    "trial": r"\b(?:trial\w*|evaluat\w*|demo)\b|试用",
    "resolve": r"\b(?:success\w*|works|worked|working now|resolved|solved|fixed|all good)\b",
    "possession": (
        r"\b(?:i|my|we|our|me|one of|having|experiencing|got|received|tried|trying|"
        r"keeps?|stopped)\b"
    ),
    "polite": (
        r"\b(?:feel free|reach out|if (?:you|there|anyone)|should (?:you|there)|if any|"
        r"contact (?:us|me)|let (?:us|me) know|any (?:further |other |more |additional "
        r")?(?:assistance|issue|question|trouble|problem)|in case of|for (?:further |"
        r"any )?assistance)\b"
    ),
    "standard": (
        r"\b(?:before activat\w*|automatic update|only (?:be )?activated once|only "
        r"(?:be )?used once|please (?:note|make sure|ensure)|please (?:find|see) "
        r"attached|to activate (?:the|your) licens\w*|when activat\w* (?:your|the) "
        r"(?:license|software)|thank you for (?:your )?(?:renew\w*|purchas\w*|"
        r"interest)|admin(?:istrator)? (?:privileges|permissions|rights)|per (?:device|"
        r"machine|user|computer)|you may|you can|you need to|do not hesitate|is (?:now "
        r")?available for download)\b"
    ),
    "answer": (
        r"\b(?:sorry|apologi\w*|please (?:try|ask|check|confirm|provide|share)|could "
        r"you (?:try|share|send|provide)|i have reset|we have reset|sent to you|we "
        r"suggest|we recommend|make sure|we will|let me check|are you|you were|you are|"
        r"your serial|we found|you should|try (?:to )?activat\w*|looking into|on "
        r"(?:our|my) end|your (?:license|key|issue|problem))\b"
    ),
    "service": (
        r"\b(?:activation (?:service|server)|license server|server (?:issue|error|"
        r"problem|unavailable|outage)|service (?:interruption|disruption)|temporary "
        r"(?:issue|outage|service)|firewall|unable to (?:reach|connect)|failed to "
        r"(?:reach|connect)|connect to (?:the )?(?:license|activation) server)\b"
    ),
    "account": r"\b(?:sign[ -]?in|log[ -]?in|account|password)\b",
    "expired": r"\b(?:expir\w*|due for renewal|no longer (?:valid|active)|subscription ended)\b",
}
reT = {k: re.compile(v, re.I) for k, v in T.items()}


def events(t):
    return {k for k, p in reT.items() if p.search(t)}


def basic(t):
    ev = events(t)
    b = set(ev)

    def has(*k):
        return all(key in ev for key in k)

    def anyof(*k):
        return any(key in ev for key in k)

    if has("activate", "fault"):
        b.add("actfault")
    if has("activate", "error"):
        b.add("acterror")
    if has("activate", "attempt"):
        b.add("trying")
    if has("activate", "screen"):
        b.add("actscreen")
    if has("key", "fault"):
        b.add("keyfault")
    if has("license", "error"):
        b.add("licerror")
    if has("key", "error"):
        b.add("keyerror")
    if has("reset", "req"):
        b.add("askreset")
    if has("transfer") and anyof("license", "key", "activate", "reset", "equip", "req"):
        b.add("move")
    if has("equip") and anyof("activate", "license", "reset", "key", "transfer"):
        b.add("machine")
    if has("reset") and anyof("license", "key", "activate", "transfer"):
        b.add("resetkey")
    if has("install", "fault"):
        b.add("insterr")
    if has("screen", "fault"):
        b.add("visual")
    if has("new", "fault") and anyof("activate", "key", "license"):
        b.add("newfail")
    if has("fault") and anyof("activate", "key") and anyof("screen", "possession", "attempt"):
        b.add("report")
    if has("activate", "fault") and anyof("attempt", "possession"):
        b.add("afuser")
    if has("key", "fault", "possession"):
        b.add("kfuser")
    if has("server") and anyof("activate", "license", "error"):
        b.add("network")
    if has("install") and anyof("error", "screen") and not anyof("activate", "key"):
        b.add("installonly")
    if has("activate", "trial"):
        b.add("trialact")
    if has("locked") and anyof("key", "activate"):
        b.add("used")
    return b


def split(t):
    return [nt(a) for a in sent.split(t) if len(a.strip()) >= 4]


def summarize(row, cache=None, docout=None):
    if cache is None:
        cache = {}

    def look(t):
        if t not in cache:
            cache[t] = basic(t)
        return cache[t]

    scopes = [
        "title",
        "first",
        "reply",
        "all",
        "msg",
        "problem",
        "response",
        "literal",
        "start",
        "later",
        "last",
        "anyq",
    ]
    out = {k: set() for k in scopes}
    out["title"] = look(nt(row["subject"]))
    out["all"].update(out["title"])
    out["literal"].update(out["title"])
    t = [row["opening"]] + row["replies"]
    for i, txt in enumerate(t):
        msg = set()
        ctx = []
        for line in split(txt):
            b = look(line)
            out["literal"].update(b)
            if "polite" in b and not ("error" in b or "attempt" in b):
                continue
            if "standard" in b and not b.intersection(
                {"error", "screen", "transfer", "attempt", "service"}
            ):
                continue
            msg.update(b)
            out["first" if i == 0 else "reply"].update(b)
            out["all"].update(b)
            out["start" if i == 0 else "later"].update(b)
            if i == len(t) - 1:
                out["last"].update(b)
            req = ("answer" not in b) or bool(b & {"attempt", "possession", "req"})
            out["problem" if req else "response"].update(b)
            if docout is not None:
                docout["clean"].append(line)
                docout["problem" if req else "response"].append(line)
                if b & {
                    "fault",
                    "error",
                    "activate",
                    "key",
                    "locked",
                    "transfer",
                    "equip",
                    "screen",
                    "reset",
                    "service",
                }:
                    docout["focus"].append(line)
                if b & {"fault", "screen", "transfer", "reset", "locked", "service", "attempt"}:
                    docout["complaint"].append(line)
                if b & {"activate", "key", "license", "transfer", "reset", "offline"}:
                    docout["action"].append(line)
                if b & {
                    "activate",
                    "key",
                    "license",
                    "transfer",
                    "reset",
                    "offline",
                    "fault",
                    "screen",
                    "install",
                    "service",
                }:
                    ctx.append(line)
        out["msg"].update(msg)
        if msg & {"fault", "error", "screen", "attempt", "locked"}:
            out["anyq"].update(msg)
        if docout is not None and msg & {"fault", "error", "attempt", "screen", "locked"}:
            docout["ops"].extend(ctx)
        for e in (
            "activate",
            "key",
            "license",
            "reset",
            "transfer",
            "equip",
            "service",
            "offline",
            "new",
            "renew",
            "trial",
        ):
            if e in msg:
                for ev in (
                    "error",
                    "fault",
                    "attempt",
                    "screen",
                    "transfer",
                    "equip",
                    "locked",
                    "req",
                    "new",
                    "renew",
                    "reset",
                    "resolve",
                    "offline",
                    "trial",
                ):
                    if ev in msg and ev != e:
                        for k in ("msg", ("start" if i == 0 else "later")):
                            out[k].add(e + "+" + ev)
    return out


def collect(rows, docs=False):
    from collections import defaultdict

    seen = {}
    sets = []
    sentences = []
    for row in rows:
        doc = defaultdict(list) if docs else None
        sets.append(summarize(row, seen, doc))
        if docs:
            sentences.append({k: " ".join(v) for k, v in doc.items()})
    return sets, sentences
