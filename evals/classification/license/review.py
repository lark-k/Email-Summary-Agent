"""Local activation review, using only text visible in the conversation.

Pass scores after the frozen SVM class biases. The class order is activation,
reset, trial, renewal and other. This module does not need labels, training
samples, URLs, customer identity, date, fold ID, network or a model runtime.
"""

import re
import unicodedata
from functools import lru_cache

import numpy as np

ACTIVATION, RESET, TRIAL, RENEWAL, OTHER = range(5)
MAX_GAP = 1.0
SENTENCE = re.compile(r"(?:[\n\r]+|(?<=[.!?。！？])\s+)")

# Look for co-occurrence within a sentence before aggregating by turn.
_SENTENCE_PATTERNS = {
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
    "trial": r"\b(?:trial\w*|evaluat\w*|demo)\b|试用",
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
    "service": (
        r"\b(?:activation (?:service|server)|license server|server (?:issue|error|"
        r"problem|unavailable|outage)|service (?:interruption|disruption)|temporary "
        r"(?:issue|outage|service)|firewall|unable to (?:reach|connect)|failed to "
        r"(?:reach|connect)|connect to (?:the )?(?:license|activation) server)\b"
    ),
    "expired": r"\b(?:expir\w*|due for renewal|no longer (?:valid|active)|subscription ended)\b",
}
# Keep direct requests even when the same paragraph contains a polite closing.
_TURN_PATTERNS = {
    "transfer": (
        r"\b(?:transferr?(?:ing|ed|s)?|reassign\w*|leaving|retir\w*|resign\w*|change "
        r"(?:users?|employees?)|(?:previous|former|new|old|different|another) "
        r"(?:employee|staff|colleague))\b"
    ),
    "reassign": r"\b(?:reassign\w*|transferr?(?:ing|ed|s)?|leaving|retir\w*|resign\w*)\b",
    "hardware": (
        r"\b(?:new|different|another|other|previous|original|change\w*|old|lost|stolen|"
        r"replaced?|replacement)\b.{0,22}\b(?:machine|laptop|computer|pc|employee|user|"
        r"device|equipment)s?\b"
    ),
    "reset": r"\b(?:reset\w*|deactivat\w*|unbind\w*|unregister\w*)\b",
    "asked": (
        r"\b(?:need\w*|please|can|could|possible|help|want\w*|would|has to be|ask\w*|"
        r"request\w*|require\w*|like to)\b.{0,38}\b(?:reset\w*|deactivat\w*)\b|"
        r"\b(?:reset\w*|deactivat\w*)\b.{0,30}\b(?:pleas\w*|needed|required|possible)\b"
    ),
    "activate": r"\b(?:re)?activat\w*",
    "key": r"\b(?:serial\w*|key\w*)\b|\[id\]",
    "failure": (
        r"\b(?:trouble|problem|issue|error|fail\w*|unable|cannot|could not|not able|"
        r"difficult\w*|not possible|invalid|wrong|incorrect|during|trying|tried|not "
        r"allow(?:ing)?)\b.{0,45}\b(?:re)?activat\w*|\b(?:re)?activat\w*.{0,"
        r"38}\b(?:fail\w*|problem|issue|invalid|error|not working)\b"
    ),
    "trial": r"\b(?:trial|evaluation)\b",
    "trialclose": (
        r"\b(?:expired?|end\w*|extend\w*|extension|days?|issued?|activate\w*|started?|"
        r"more time|only|granted|free)\b.{0,28}\b(?:trial|evaluation)\b|\b(?:trial|"
        r"evaluation)\b.{0,35}\b(?:period|expired?|end\w*|extend\w*|extension|days?|"
        r"issued?|started?|more time|only|granted|free)\b"
    ),
    "bill": (
        r"\b(?:payments?|bank|funds?|wire|money|price|checkout|paid|debit|credit card|"
        r"delivery status|automated message|notification|delivery failure|postmaster|"
        r"undeliver\w*|message could not be delivered)\b"
    ),
    "bounce": (
        r"\b(?:not (?:be )?deliver\w*|undeliver\w*|postmaster|delivery (?:fail\w*|"
        r"status)|automated (?:reply|response)|out of office|recipient\w*|mail "
        r"delivery|mailbox|your message (?:was|could|has)|spam|blocked by)\b"
    ),
    "used": (
        r"\b(?:already (?:been )?(?:in use|used|activat\w*)|in use|limit reached|"
        r"previously activat\w*|maximum number|exceed\w*)\b"
    ),
    "network": (
        r"(?:service (?:interruption|outage|disruption)|licens\w* server|activation "
        r"(?:server|service)|server (?:problem|error|issue)|technical issue|trouble "
        r"(?:on|with) (?:our|the) (?:end|server))"
    ),
}
SENTENCE_CUES = {k: re.compile(v) for k, v in _SENTENCE_PATTERNS.items()}
TURN_CUES = {k: re.compile(v) for k, v in _TURN_PATTERNS.items()}


def normalize(s):
    s = unicodedata.normalize("NFKC", s).casefold().replace("’", "'").replace("licence", "license")
    s = re.sub(r"\bcan[ ']*t\b|\bcan not\b", "cannot", s)
    s = re.sub(
        r"\b(is|have|did|does|do|was|were|could|would|has|had|should|are)n[' ]?t\b", r"\1 not", s
    )
    s = re.sub(r"\bre[- ]?(activat|install|set|format)", r"re\1", s)
    return " ".join(s.split())


def _sentence(text):
    hits = {key for key, pattern in SENTENCE_CUES.items() if pattern.search(text)}
    if {"activate", "fault"} <= hits:
        hits.add("activation_problem")
    if {"activate", "attempt"} <= hits:
        hits.add("attempted_activation")
    if {"install", "fault"} <= hits:
        hits.add("install_problem")
    if {"req", "reset"} <= hits:
        hits.add("reset_request")
    if (
        "fault" in hits
        and hits & {"activate", "key"}
        and hits & {"screen", "possession", "attempt"}
    ):
        hits.add("reported_problem")
    if {"new", "fault"} <= hits and hits & {"activate", "key", "license"}:
        hits.add("new_license_problem")
    return frozenset(hits)


def _turn(text):
    return {key for key, pattern in TURN_CUES.items() if pattern.search(text)}


def _signals(row, match):
    subj = normalize(row["subject"])
    opening = normalize(row["opening"])
    later = normalize(" ".join(row["replies"]))
    title = match(subj)
    ts, first, last = _turn(subj), _turn(opening), _turn(later)
    start, reply = set(), set()
    literal = set(title)
    for j, body in enumerate([row["opening"], *row["replies"]]):
        for part in SENTENCE.split(body):
            if len(part.strip()) < 4:
                continue
            hits = match(normalize(part))
            literal.update(hits)
            if "polite" in hits and not hits & {"error", "attempt"}:
                continue
            if "standard" in hits and not hits & {
                "error",
                "screen",
                "transfer",
                "attempt",
                "service",
            }:
                continue
            (reply if j else start).update(hits)
    visible = title | start | reply

    # Is the requested action a machine/user change or a reset of an occupied serial?
    move = (
        "reassign" in (first | ts)
        and bool(first & {"key", "activate", "hardware"} or "license" in start)
        and "bill" not in first
        and "trial" not in visible
    )
    move_in_reply = (
        "transfer" in last
        and {"equip", "reset"} <= reply
        and "trial" not in visible
        and ("reset_request" in reply or "activation_problem" not in start)
        and ("activation_problem" not in title or "asked" in last)
    )
    reset_request = (
        {"asked", "hardware"} <= first
        and "activation_problem" not in title
        and "trial" not in visible
    )
    occupied = (
        {"used", "asked"} <= last and "reported_problem" not in start and "trial" not in title
    )

    # Distinguish a trial period request from a failed activation in an existing trial thread.
    bounced = "bounce" in last and "key" not in reply and "activation_problem" not in start
    trial_terms = {"trial", "trialclose"} <= last and "trial" not in title and "bill" not in first
    trial_failed = (
        "trial" in title
        and "bounce" not in last
        and (
            (("activation_problem" in reply or "failure" in last) and "transfer" not in reply)
            or {"key", "fault", "reset"} <= reply
        )
    )
    trial_only = (
        "trial" in title
        and not reply & {"activation_problem", "reset", "reported_problem"}
        and "activation_problem" not in start
        and not trial_failed
    )

    # Plain file delivery and installation support do not demonstrate activation failure.
    file_only = "offline" in literal and not visible & {"fault", "attempt"}
    install_only = (
        "install_problem" in title and "activation_problem" not in start and "activate" not in title
    )
    sales_only = bool(title & {"renew", "trial"}) and not visible & {
        "fault",
        "reset",
        "locked",
        "screen",
    }

    # A specific error can outweigh a competing generic class within a bounded score gap.
    explicit = ("activation_problem" in title and not move and "transfer" not in start) or {
        "offline",
        "activation_problem",
    } <= start
    connection = (
        {"attempted_activation", "screen"} <= start
        and "network" in last
        and "transfer" not in start
    )
    new_key = {"new_license_problem", "screen", "locked"} <= start and "reset" not in start
    expiring = {"expired", "attempt", "locked"} <= start and "reset_request" not in start
    failed_key = (
        {"activation_problem", "reset"} <= reply
        and "key" in last
        and not last & {"used", "asked", "hardware"}
        and "transfer" not in reply
    )
    first_failure = (
        ("activation_problem" in start or "failure" in first)
        and not start & {"transfer", "reset"}
        and not first & {"hardware", "bill"}
        and "trial" not in visible
        and bool(start & {"key", "reported_problem"})
    )
    return {
        "transfer": move,
        "reset": move_in_reply or reset_request or occupied,
        "trial": trial_terms,
        "decline": file_only or install_only or sales_only or bounced or trial_only,
        "exclude_rescue": move or move_in_reply or trial_terms or bounced or install_only,
        "fault": explicit or connection or new_key or expiring,
        "reset_fault": failed_key,
        "trial_fault": trial_failed,
        "other_fault": first_failure,
    }


def extract(rows):
    """Return boolean indicators only. The temporary sentence cache is local to the batch."""
    match = lru_cache(maxsize=16384)(_sentence)
    try:
        found = [_signals(row, match) for row in rows]
    finally:
        match.cache_clear()
    return {key: np.array([row[key] for row in found], dtype=bool) for key in found[0]}


def classify(scores, cues, gap=MAX_GAP, *, rescue=True, filter_fp=True):
    """Return one prediction per conversation without modifying the input scores."""
    s = np.asarray(scores, dtype=np.float64)
    if s.ndim != 2 or s.shape[1] != 5 or not np.isfinite(s).all():
        raise ValueError("Expected finite, calibrated five-class scores.")
    base = s.argmax(1)
    alt = s[:, 1:].argmax(1) + 1
    margin = s[:, ACTIVATION] - s[:, 1:].max(1)
    result = base.copy()
    if filter_fp:
        transfer = cues["transfer"] | cues["reset"]
        plausible = (alt == RESET) | (cues["transfer"] & (s[:, RESET] > -1.0))
        result[(base == ACTIVATION) & transfer & plausible] = RESET
        result[(result == ACTIVATION) & cues["decline"]] = OTHER
        result[(base == ACTIVATION) & cues["trial"]] = TRIAL
    if rescue:
        fault = (
            cues["fault"]
            | (cues["trial_fault"] & (alt == TRIAL))
            | (cues["reset_fault"] & (alt == RESET))
            | (cues["other_fault"] & (alt == OTHER))
        )
        recover = fault & ~cues["exclude_rescue"] & (alt != RENEWAL) & (margin > -gap)
        result[recover] = ACTIVATION
    assert np.array_equal(result == RENEWAL, base == RENEWAL)
    assert np.all((result == base) | (result == ACTIVATION) | (base == ACTIVATION))
    return result
