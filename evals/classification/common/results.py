"""Summaries and portable, order-sensitive checks of categorical decisions."""

from hashlib import sha256

import numpy as np


def digest(*columns):
    """Hash lengths and little-endian integers, independent of the host's NumPy dtype."""
    h = sha256()
    for values in columns:
        data = np.asarray(values, dtype="<i8").ravel()
        h.update(len(data).to_bytes(8, "little"))
        h.update(data.tobytes())
    return h.hexdigest()


def per_class(labels, pred, codes, classes):
    result = {}
    for k in classes:
        actual = labels == k
        chosen = pred == k
        correct = int((actual & chosen).sum())
        total = int(actual.sum())
        called = int(chosen.sum())
        result[codes[k]] = dict(
            support=total,
            predicted=called,
            correct=correct,
            precision=correct / max(1, called),
            recall=correct / max(1, total),
            f1=2 * correct / max(1, total + called),
        )
    return result


def license_metrics(labels, pred):
    from ..license.settings import CFG

    by_class = per_class(labels, pred, CFG["labels"], range(4))
    return dict(
        count=len(labels),
        license=int((labels != 4).sum()),
        correct_dispatch=int(((pred != 4) & (labels == pred)).sum()),
        missed=int(((labels != 4) & (pred == 4)).sum()),
        wrong_class=int(((labels != 4) & (pred != 4) & (pred != labels)).sum()),
        false_dispatch=int(((labels == 4) & (pred != 4)).sum()),
        macro_f1=sum(d["f1"] for d in by_class.values()) / 4,
        per_class=by_class,
        decision_sha256=digest(labels, pred),
    )


def platform_metrics(labels, seq, result):
    from ..platform.settings import ACTIVE, CODES

    def snapshot(code, auto):
        target = labels != 12
        business = int((target & auto).sum())
        return dict(
            automatic=int(auto.sum()),
            business_automatic=business,
            business_coverage=business / max(1, int(target.sum())),
            correct=int((auto & (labels == code)).sum()),
            automatic_per_class=per_class(labels[auto], code[auto], CODES, ACTIVE),
            full_per_class=per_class(labels, np.where(auto, code, 12), CODES, ACTIVE),
        )

    events = result["events"]
    return dict(
        count=len(labels),
        business=int((labels != 12).sum()),
        updates=len(seq["row"]),
        first=snapshot(seq["a_code"], seq["a_auto"]),
        latest=snapshot(result["code"], result["auto"]),
        ever_queued=int(result["ever_pilot"].sum()),
        decision_sha256=digest(
            labels,
            seq["a_code"],
            seq["a_auto"],
            seq["a_keep"],
            seq["row"],
            seq["turn"],
            events["prev"],
            events["next"],
            events["after_auto"],
            events["reason"],
            result["code"],
            result["auto"],
            result["ever_pilot"],
        ),
    )
