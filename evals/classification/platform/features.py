"""Construct first and later customer-message views, independently of supervised labels."""

import re

import numpy as np
from sklearn.feature_extraction import FeatureHasher
from sklearn.preprocessing import normalize

from . import intent, markers, models, prompts, transaction
from .actions import actions, event_stream
from .requests import similarity
from .text import encode_x, messages
from .window import project


def texts(d):
    title = d["subject"]
    op = d["opening"]
    rr = d["replies"]
    rep = "\n".join(rr)
    return {
        "title": (title, ""),
        "open": (title, op),
        "reply": (title, rep) if rep else ("", ""),
        "thread": (title, "\n".join([op[:650], rep[:1300]])),
    }


def latest(cases):
    a = markers.production(cases)
    brief = []
    for case in cases:
        _, posts = messages(case)
        _, txt, _, _ = posts[0]
        ack = bool(
            re.search(
                (
                    r"\b(?:okay|noted|received|acknowledged|understood|thanks|thank you|got it|"
                    r"confirmed|great)\b|多谢|收到|好的"
                ),
                txt,
            )
        )
        request = bool(
            re.search(
                (
                    r"\?|？|\b(?:please|kindly|could you|would you|can you|we need|i need|send|"
                    r"share|provide|let me know|request|need to|attached)\b|请|希望"
                ),
                txt,
            )
        )
        change = bool(
            re.search(
                (
                    r"\b(?:instead|changed?|updated?|now|finally|decided|went ahead|proceed|"
                    r"approved|confirmed|attached|revised|amend\w*|extra|additional|cancel\w*|go "
                    r"ahead)\b|改为|调整|决定|取消|新增"
                ),
                txt,
            )
        )
        brief.append([ack and (not request) and len(txt) < 160, request, change])

    h = np.stack([intent.cue(case)["flags"] for case in cases]).astype(bool)
    return dict(x=a, h=h, brief=np.asarray(brief, bool))


def windows(rows):
    """Input contains only customer messages in chronological order."""
    first, updates, current, indices, turns = [], [], [], [], []
    for i, row in enumerate(rows):
        prior = []
        for turn, item in enumerate(row["messages"], 1):
            doc = dict(item, subject=row["subject"], opening=item["opening"][:2000], replies=[])
            prior.append(doc["opening"])
            if turn == 1:
                first.append(doc)
                continue
            current.append(doc)
            indices.append(i)
            turns.append(turn)
            updates.append(project(row["subject"], prior))
    return first, updates, current, np.array(indices, int), np.array(turns, int)


def base_features(docs, real):
    if real > len(docs):
        raise ValueError("Real rows must precede synthetic examples.")
    x, facts, bonus, changes = encode_x(docs)
    hasher = FeatureHasher(
        n_features=2**15, input_type="string", alternate_sign=False, dtype=np.float32
    )
    x["direct"] = normalize(hasher.transform(actions(doc) for doc in docs[:real]))
    rules = np.stack([transaction.evidence(event_stream(doc)) for doc in docs[:real]])
    signals = dict(bonus=bonus, changes=changes, rules=rules)
    return x, facts, signals


def matrices(sparse, facts, embeddings, reference=None):
    """Cross a new query with training vectors, or build the training kernels."""
    x, y, z = (sparse, facts, embeddings) if reference is None else reference
    gram = {k: (normalize(v) @ normalize(x[k]).T).toarray() for k, v in sparse.items()}
    gram["intent"] = facts @ y.T
    for key in ("title", "open", "thread"):
        gram["e-" + key] = similarity(embeddings[key], z[key])
    return models.kernels(gram.__getitem__)


def model_cues(docs, opening, prototypes):
    rows = [intent.cue(d) for d in docs]
    return {
        **{k: np.stack([r[k] for r in rows]) for k in rows[0]},
        "proto": (opening[: len(docs)] @ prototypes.T).reshape(len(docs), 12, -1).mean(2) * 20,
    }


def encode_views(docs, real, encoder, *, follow=False):
    fields = [texts(d) for d in docs]
    vectors = {k: encoder.embed([v[k] for v in fields]) for k in ("title", "open", "thread")}
    views = docs[:real]
    vectors["ask"] = encoder.embed([("", intent.one(v)) for v in views])
    language, questions = encoder.semantic([prompts.message(v) for v in views], follow=follow)
    return vectors, language, questions


def _prepare(docs, real, encoded, prototypes, reference):
    vectors, language, questions = encoded
    sparse, facts, signals = base_features(docs, real)
    kernels = matrices(sparse, facts, vectors, reference)
    cues = model_cues(docs[:real], vectors["open"], prototypes)
    marks = markers.production(docs[:real])
    extra = dict(flags=cues["flags"], markers=marks, language=language, questions=questions)
    requests = dict(
        ask=vectors["ask"],
        opening=vectors["open"][:real],
        subject=vectors["title"][:real],
        indicators=normalize(marks.astype("f")),
        local=normalize(language.astype("f")),
    )
    return (
        (sparse, facts, vectors),
        dict(matrices=kernels, signals=signals, cues=cues),
        extra,
        requests,
    )


def prepare(docs, real, encoded, prototypes, reference=None):
    if reference is None:
        return _prepare(docs, real, encoded, prototypes, None)
    if real != len(docs):
        raise ValueError("Query views cannot include synthetic training rows")

    # Preserve the 224-row query matrix products of the original replay. Different
    # BLAS batch sizes can otherwise change a few low-order float32 bits.
    def portion(data, slice_):
        if isinstance(data, dict):
            return {k: portion(v, slice_) for k, v in data.items()}
        return data[slice_]

    def combine(rows):
        if isinstance(rows[0], dict):
            return {k: combine([item[k] for item in rows]) for k in rows[0]}
        return np.concatenate(rows)

    blocks = []
    for start in range(0, real, 224):
        part = slice(start, start + 224)
        vectors = tuple(portion(v, part) for v in encoded)
        block = docs[part]
        blocks.append(_prepare(block, len(block), vectors, prototypes, reference)[1:])
    return None, *(combine(items) for items in zip(*blocks, strict=True))
