"""Label-free training and evaluation kernels, built from cleaned turns and E5 vectors."""

import re
import unicodedata

import numpy as np
import scipy.sparse as sp
from sklearn.feature_extraction.text import HashingVectorizer
from sklearn.preprocessing import normalize as unit

from . import actions, control_cues, events, intent, language, resolution, review, stages
from .routing import FEATURES
from .settings import CFG


def tidy(txt):
    t = unicodedata.normalize("NFKC", txt).casefold()
    t = re.sub(r"\b(?:re|fwd?|回复|转发)\s*:\s*", " ", t)
    t = re.sub(r"\b\d+(?:[./-]\d+)*\b", " NUM ", t)
    t = re.sub(r"\b[\da-z]{9,}\b", lambda m: " ID " if any(a.isdigit() for a in m[0]) else m[0], t)
    return " ".join(t.split())


def components(r):
    title, op, rep = tidy(r["subject"]), tidy(r["opening"]), [tidy(v) for v in r["replies"]]
    last = rep[-1] if rep else op
    return dict(
        subject=title,
        opening=op,
        replies=" ".join(rep),
        last=last,
        thread=" ".join([title, title, op, *rep]),
        title_body=" ".join([title, title, op]),
        combo=" ".join([title, title, op, *rep, last]),
    )


def vectors(sentences, analyzer):
    enc = HashingVectorizer(
        analyzer=analyzer,
        ngram_range=(1, 2) if analyzer == "word" else (3, 5),
        n_features=2**20,
        alternate_sign=False,
        lowercase=True,
        norm=None,
        dtype=np.float32,
    )
    a = enc.transform(sentences)
    a.data = 1.0 + np.log(a.data)
    return unit(a, copy=False)


def bag(bags, known=()):
    # Training coordinates come first. Keep unseen indicators until after
    # normalization, so a new event still contributes to the query's length.
    terms = sorted(set().union(*bags).difference(known), key=str)
    vocabulary = [*known, *terms]
    lookup = {key: i for i, key in enumerate(vocabulary)}
    cols = np.array([lookup[k] for row in bags for k in sorted(row, key=str)], dtype=np.int32)
    bounds = np.cumsum([0] + [len(row) for row in bags])
    matrix = sp.csr_matrix(
        (np.ones(len(cols), dtype=np.float32), cols, bounds), shape=(len(bags), len(lookup))
    )
    return matrix, vocabulary


def _cross(x, y, batch):
    result = np.empty((x.shape[0], y.shape[0]), dtype="f")
    for j in range(0, x.shape[0], batch):
        result[j : j + batch] = (x[j : j + batch] @ y.T).toarray()
    return result


def _action(query, reference):
    m = CFG["feature_mix"]
    parts = {}
    for k in m["words"]:
        x, y = query["text"][k], reference["text"][k]
        parts[k] = sum(w * _cross(x[tag], y[tag], 192) for tag, w in m["lexical"].items())
    for key in m["semantic"]:
        x, y = query["emb"][key], reference["emb"][key]
        out = np.empty((len(x), len(y)), dtype="f")
        for start in range(0, len(x), 256):
            out[start : start + 256] = np.exp(-12 * np.maximum(1 - x[start : start + 256] @ y.T, 0))
        if key == "replies":
            out[(x * x).sum(1) == 0] = 0
            out[:, (y * y).sum(1) == 0] = 0
        parts["e5-" + key] = out
    dialog = sum((v / 100) * parts[k] for k, v in m["words"].items())
    for k, v in m["semantic"].items():
        dialog += (v / 100) * parts["e5-" + k]
    a, b = query["business"], reference["business"]
    business = sum(w * unit(a[k]) @ unit(b[k]).T for k, w in m["business"].items())
    w = m["business_weight"]
    return (1 - w) * dialog + w * business.astype("f")


def _semantic(action, query, reference):
    semantic = 0.48 * action
    semantic += 0.25 * _cross(query["phrases"], reference["phrases"], 256)
    sem = np.zeros_like(semantic)
    for name, w in [("body", 0.22), ("thread", 0.4), ("replies", 0.38)]:
        x = unit(query["emb"][name].astype("f"))
        # Preserve the symmetric BLAS path used to build the frozen training matrix.
        y = x if query is reference else unit(reference["emb"][name].astype("f"))
        sim = np.exp(-3 * np.maximum(1.0 - x @ y.T, 0.0))
        sim[(x * x).sum(1) == 0] = 0
        sim[:, (y * y).sum(1) == 0] = 0
        sem += w * sim
    semantic += 0.15 * sem
    origin = reference["context"]
    cues = origin if query is reference else query["context"][:, : origin.shape[1]]
    semantic += 0.12 * _cross(cues, origin, 256)
    return semantic


def build(rows, emb, *, reference=None, export=False):
    """Build square training kernels or cross new examples with frozen training vectors."""
    text = [components(row) for row in rows]
    known = reference["vocabulary"] if reference is not None else {}
    vocabulary = {}
    context = control_cues.collect(rows, docs=True)[0]
    fields = [
        "title",
        "first",
        "reply",
        "all",
        "msg",
        "problem",
        "response",
        "literal",
        "last",
        "anyq",
    ]
    x, vocabulary["context"] = bag(
        [{(scope, t) for scope in fields for t in row[scope]} for row in context],
        known.get("context", ()),
    )
    phrases = HashingVectorizer(
        analyzer="word",
        ngram_range=(2, 3),
        n_features=2**21,
        alternate_sign=False,
        norm=None,
        dtype=np.float32,
    ).transform(v["thread"] for v in text)
    phrases.data = 1 + np.log(phrases.data)
    mix = CFG["feature_mix"]
    word_vectors = {
        k: {tag: vectors([row[k] for row in text], tag) for tag in mix["lexical"]}
        for k in mix["words"]
    }
    query = dict(
        text=word_vectors,
        business=language.indicators(rows),
        emb=emb,
        context=unit(x.astype("f")),
        phrases=unit(phrases.astype("f")),
        vocabulary=vocabulary,
    )
    origin = query if reference is None else reference
    action = _action(query, origin)
    semantic = _semantic(action, query, origin)
    result = dict(action=action, semantic=semantic)
    if reference is not None:
        result["diagonal"] = _action(query, query).diagonal().copy()
    if export:
        result["reference"] = query
    parts = [events.features(row) for row in rows]
    events.detect.cache_clear()
    data = {}
    for j, key in enumerate(["placement", "trajectory", "signals"]):
        matrix, vocabulary[key] = bag([part[j] for part in parts], known.get(key, ()))
        data[key] = matrix.astype(float)
    data["context"] = x.astype(float)
    flags = []
    for name, mod in [("stages", stages), ("intent", intent), ("resolution", resolution)]:
        names, vals = mod.encode(rows)
        data[name] = sp.csr_matrix(vals, dtype=float)
        flags.append({k: v.astype(bool) for k, v in zip(names, vals.T, strict=True)})
    markers = [actions.features(row)[0] for row in rows]
    actions.tag.cache_clear()
    signals = {k: np.asarray([m[k] for m in markers], bool) for k in FEATURES}
    result.update(
        blocks=data,
        flags=flags,
        cues=review.extract(rows),
        has=np.array([bool(r["replies"]) for r in rows]),
        signals=signals,
    )
    return result
