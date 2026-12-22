"""Version 1 of the input signatures shared by both datasets and their migration.

Keep this module free of database dependencies so frozen historical inputs can be
grouped with the same rules even after the original mail has been deleted.
"""

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

NEAR_THRESHOLD = 0.85
MIN_NEAR_CHARS = 48


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_body(body: str) -> str:
    value = unicodedata.normalize("NFKC", body).casefold()
    value = "".join(c for c in value if not unicodedata.category(c).startswith("C") or c.isspace())
    return re.sub(r"\s+", " ", value).strip()


def body_fingerprint(body: str) -> dict[str, Any] | None:
    value = normalize_body(body)
    if not value:
        return None
    return {
        "hash": digest(value),
        "length": len(value),
        "shingles": sorted({digest(value[i : i + 5]) for i in range(len(value) - 4)})
        if len(value) >= MIN_NEAR_CHARS
        else [],
    }


def template_signature(address: str | None, subject: str | None, body: str) -> str | None:
    """Short requests need matching context as well as a matching template."""
    _, separator, domain = (address or "").rpartition("@")
    domain = domain.strip().casefold()
    topic = re.sub(r"^(?:(?:re|fw|fwd|回复|转发)\s*:\s*)+", "", normalize_body(subject or ""))
    if not separator or not domain or not topic:
        return None

    # Normalize case numbers and product keys without erasing ordinary request words.
    def mask(text: str) -> str:
        return re.sub(r"[a-z0-9]+", lambda m: m[0] if m[0].isalpha() else "#", text)

    template = mask(normalize_body(body))
    if len(re.sub(r"[^\w]", "", template)) < 10:
        return None
    return digest("\n".join((domain, mask(topic), template)))


def duplicate_reason(left: dict[str, Any], right: dict[str, Any]) -> str | None:
    for key, reason in (
        ("message_ids", "message_id"),
        ("gmail_threads", "gmail_thread_id"),
        ("message_keys", "message_fingerprint"),
    ):
        if set(left[key]) & set(right[key]):
            return reason
    for a in left["bodies"]:
        for b in right["bodies"]:
            if a["hash"] == b["hash"]:
                return "body_fingerprint"
            if min(a["length"], b["length"]) < MIN_NEAR_CHARS:
                continue
            aa, bb = a["shingles"], b["shingles"]
            # Sorted unique shingles. The shorter set bounds the intersection,
            # so we can skip most candidates before allocating a set.
            if not aa or not bb or min(len(aa), len(bb)) / max(len(aa), len(bb)) < NEAR_THRESHOLD:
                continue
            common = len(set(aa).intersection(bb))
            if common / (len(aa) + len(bb) - common) >= NEAR_THRESHOLD:
                return "near_duplicate"
    if set(left.get("templates", ())) & set(right.get("templates", ())):
        return "same_template"
    return None


IDENTITIES = ("message_ids", "message_keys", "gmail_threads")


def permanent_signature(source: Mapping[str, Any]) -> dict[str, Any]:
    """No raw addresses, message IDs, subjects or body text in the permanent index."""
    return {
        **{key: sorted(digest(v) for v in source[key]) for key in IDENTITIES},
        "bodies": source["bodies"],
        "templates": source.get("templates", []),
    }


def signature_hash(signature: dict) -> str:
    return digest(json.dumps(signature, sort_keys=True, separators=(",", ":")))


def lookup_keys(signature: dict) -> list[str]:
    """A lossless candidate index. Always verify candidates with duplicate_reason."""
    keys = {v for key in (*IDENTITIES, "templates") for v in signature.get(key, [])}
    for body in signature["bodies"]:
        keys.add(body["hash"])
        shingles = body["shingles"]
        # A Jaccard match must share at least threshold * n shingles of each set.
        # Thus its first shared shingle occurs in both sorted prefixes below.
        bound = len(shingles) - int(NEAR_THRESHOLD * len(shingles)) + 1
        keys.update(shingles[:bound])
    return sorted(keys)


def clusters(samples: Mapping[int, tuple[int, dict]]) -> list[list[int]]:
    """Connected components of (thread id, signature) pairs, including transitive matches."""
    parent = {i: i for i in samples}
    index: dict[str, list[int]] = defaultdict(list)

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (thread_id, signature) in samples.items():
        keys = [f"thread:{thread_id}", *lookup_keys(signature)]
        candidates = {j for key in keys for j in index[key]}
        for j in candidates:
            if root(i) == root(j):
                continue
            other_id, other = samples[j]
            if thread_id == other_id or duplicate_reason(signature, other):
                parent[root(j)] = root(i)
        for key in keys:
            index[key].append(i)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in sorted(samples):
        groups[root(i)].append(i)
    return list(groups.values())
