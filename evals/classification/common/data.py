"""JSONL boundary for the two offline experiments. Never include message text in errors."""

import json
from pathlib import Path

import numpy as np


def _text(obj, key, default=None):
    value = obj.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _strings(obj, key):
    values = obj.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"{key} must be a list of strings")
    return values


def _integer(obj, key):
    value = obj.get(key)
    if type(value) is not int or not 0 <= value <= 2**31 - 1:
        raise ValueError(f"{key} must be a nonnegative 32-bit integer")
    return value


def _label(obj, codes):
    label = obj.get("label")
    if isinstance(label, str) and label in codes:
        return codes.index(label)
    if type(label) is int and 0 <= label < len(codes):
        return label
    raise ValueError("label must be a supported category code or its index")


def _message(item):
    if not isinstance(item, dict):
        raise ValueError("messages must contain objects")
    if item.get("role", "customer") != "customer":
        raise ValueError("only customer posts are accepted in chronological order")
    mode = _text(item, "mode", "expanded")
    if mode not in ("expanded", "preview", "subject_only"):
        raise ValueError("invalid message mode")
    post = dict(
        opening=_text(item, "opening"),
        attachments=_strings(item, "attachments"),
        routing=_strings(item, "routing"),
        mode=mode,
    )
    for key in ("body", "quoted", "previous"):
        if key in item:
            post[key] = _text(item, key)
    return post


def parse(row, task, training):
    """Whitelist inputs. Training-only fields are never copied to a model document."""
    if not isinstance(row, dict):
        raise ValueError("expected a JSON object")
    doc = dict(subject=_text(row, "subject"))
    if task == "license":
        from ..license.settings import CFG

        doc.update(opening=_text(row, "opening"), replies=_strings(row, "replies"))
        meta = (
            (_label(row, CFG["labels"]), _text(row, "subtype", ""), _integer(row, "fold"))
            if training
            else ()
        )
    elif task == "platform":
        from ..platform.settings import CODES

        key = _text(row, "key")
        posts = row.get("messages")
        if not key.strip() or not isinstance(posts, list) or not posts:
            raise ValueError(
                "each thread needs a stable nonempty key and at least one customer message"
            )
        doc["messages"] = [_message(v) for v in posts]
        if training:
            meta = (key, _label(row, CODES), _integer(row, "group"))
        else:
            locked = row.get("locked", False)
            if not isinstance(locked, bool):
                raise ValueError("locked must be a boolean")
            meta = (key, locked)
    else:
        raise ValueError("unexpected task")
    return doc, meta


def dataset(source, task, *, training, digest=None):
    """Read a UTF-8 path or an in-memory iterable of synthetic examples."""
    docs = []
    metadata = []

    def add(row):
        doc, meta = parse(row, task, training)
        docs.append(doc)
        metadata.append(meta)

    if isinstance(source, (str, Path)):
        with Path(source).open("rb") as stream:
            for number, raw in enumerate(stream, 1):
                # Fingerprint the exact bytes consumed, including line endings. A
                # long-running fit must never re-read a replacement file at export.
                if digest is not None:
                    digest.update(raw)
                line = raw.decode("utf-8-sig" if number == 1 else "utf-8")
                if line.strip():
                    try:
                        add(json.loads(line))
                    except ValueError as exc:
                        raise ValueError(f"{task} line {number}: {exc}") from None
    else:
        for row in source:
            add(row)
    if not docs:
        raise ValueError("the input contains no examples")
    columns = tuple(np.asarray(v) for v in zip(*metadata, strict=True))
    if task == "platform" and len(np.unique(columns[0])) != len(docs):
        raise ValueError("duplicate platform key")
    return docs, columns
