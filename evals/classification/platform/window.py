"""Project a customer-only prefix from posts that were cleaned and redacted separately.

A clipped prefix may end on a signature or a filename. Re-examine those lines
using the frozen sign-off and separator rules from the original mail cleaner.
"""

import re
import unicodedata

from .settings import CFG

HISTORY = re.compile(
    r"(?im)^\s*(?:from:\s|>+|on .{0,180}wrote:|-{2,}.{0,35}(?:forwarded|original) "
    r"message|发件人[:：])"
)
WINDOW = CFG["window"]
DELIMITERS = tuple(re.compile(p, re.I) for p in WINDOW["delimiters"])
SIGN_OFFS = tuple(re.compile(p, re.I) for p in WINDOW["sign_offs"])
TRAILING = tuple(re.compile(p, re.I) for p in WINDOW["trailing"])


def _matches(patterns, line):
    return any(p.search(line) for p in patterns)


def _signature_start(lines: list[str]) -> int | None:
    """The last sign-off before the delimiter, else the delimiter; text must precede it.

    Sign-offs on the lines right above it, like 此致 above 敬礼, belong to the signature.
    """
    filled = [bool(line.strip()) for line in lines]
    delimiter = next(
        (i for i, raw in enumerate(lines) if any(filled[:i]) and _matches(DELIMITERS, raw.strip())),
        None,
    )
    end = len(lines) if delimiter is None else delimiter
    for i in range(end - 1, -1, -1):
        if not filled[i] or not _matches(SIGN_OFFS, lines[i].strip()):
            continue
        if any(filled[:i]) and sum(filled[i + 1 : end]) <= WINDOW["max_lines_after_sign_off"]:
            while i > 0 and any(filled[: i - 1]) and _matches(SIGN_OFFS, lines[i - 1].strip()):
                i -= 1
            return i
    return delimiter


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


def project(subject, previous):
    text = "\n\n".join(filter(None, previous[-10:]))
    if len(text) > 1930:
        text = text[:400] + "\n\n" + text[-1500:]
    lines = text.splitlines()
    tags = sorted(filesigs(lines))
    lines = [line.rstrip() for line in text.strip().splitlines()]
    start = _signature_start(lines)
    if start is not None:
        lines = lines[:start]
    while lines and (not lines[-1] or _matches(TRAILING, lines[-1].strip())):
        lines.pop()
    opening = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    view = dict(
        subject=subject, opening=opening, replies=[], attachments=tags, mode="expanded", routing=[]
    )
    # A bare forward can remain in a cleaned post. Only look at text already present.
    history = HISTORY.split(text.strip(), maxsplit=1)
    if len(history) > 1:
        view["quoted"] = history[1][:3500].strip()
        view["previous"] = HISTORY.split(history[1], maxsplit=1)[0][:3500].strip()
    return view
