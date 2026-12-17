"""Score a first contact or customer update without using a ground-truth label."""

from hashlib import sha256

import numpy as np

from . import evidence, markers, quorum, risk, rival, tiers
from .gate import profile, vote
from .settings import CFG


def audit_hash(key):
    """A repeatable sample of conversations. Identity never enters a model feature."""
    salt = CFG["audit"]["salt"]
    return int.from_bytes(sha256(f"{salt}|{key}".encode()).digest()[:8], "big") / 2**64


def score(data, features, offsets, requests, keys, *, follow=False):
    """Twenty member fits and twelve raw conditional probabilities per member."""
    n = len(keys)
    for name, shape in [("fit", (20, n)), ("p", (20, n, 12))]:
        v = data[name]
        if v.shape != shape or not np.isfinite(v).all() or np.any((v < 0) | (v > 1)):
            raise ValueError(
                f"Invalid ensemble {name}, expected finite probabilities of shape {shape}"
            )
    if not np.allclose(data["p"].sum(2), 1):
        raise ValueError("Each member's category probabilities must sum to one")
    flags, cols, z, new = [features[k] for k in ("flags", "markers", "language", "questions")]
    s = profile(data, flags)
    core = vote(data, flags)[0]
    checks = {
        **evidence.total(s, data, core, z),
        **evidence.specialist(s, z),
        **evidence.signals(s, cols, z),
        **tiers.dual(s, cols, z, new),
        **tiers.review(s, cols, z, new),
    }
    checks.update(quorum.documents(s, cols))
    checks.update(quorum.corroborate(s, core, checks, cols))
    checks.update(rival.request_support(s, requests))
    checks.update(rival.secondary(s, core, checks, cols, s, offsets))
    params = CFG["follow" if follow else "first"]
    auto = risk.decide(s, core, checks, params["config"]) & (s["score"] >= params["floor"])
    audit = CFG["audit"]
    low = (s["f"] < audit["mean"]) & (data["fit"].max(0) < audit["maximum"])
    keep = low & (np.asarray([audit_hash(k) for k in keys]) >= audit["rate"])
    out = {k: s[k] for k in ("f", "p", "rank", "top", "score", "gap", "vote", "eligible")}
    out.update(
        core=core,
        auto=auto,
        low=low,
        keep=keep,
        code=np.where(s["f"] < CFG["business_threshold"], 12, s["top"]),
    )
    return out


def sequence(first, later, row, turn, latest):
    """Combine scored prefixes with the cues of the current message only."""
    n = len(first["top"])
    expected = np.ones(n, dtype=int)
    if len(row) != len(turn) or len(row) != len(later["top"]):
        raise ValueError("Each follow-up needs a conversation and a turn")
    for i, j in zip(row, turn, strict=True):
        if i < 0 or i >= n or j != expected[i] + 1:
            raise ValueError("Follow-ups must be contiguous within each conversation")
        expected[i] += 1
    seq = dict(idx=np.arange(n), row=row, turn=turn)
    for prefix, part in [
        ("a_", first),
        ("b_", later),
        ("ev_", markers.evidence(later["top"], latest)),
    ]:
        seq.update({prefix + k: v for k, v in part.items()})
    return seq
