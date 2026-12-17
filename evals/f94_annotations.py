"""Read the F94 human trackers locally. Only aggregate audit data is suitable for reports."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import unquote

from evals.poc_data import _minimize, fingerprint

from app.learning.isolation import (
    MIN_NEAR_CHARS,
    NEAR_THRESHOLD,
    digest,
    normalize_body,
)
from app.pipeline.cleaning import DEFAULT_RULES_FILE, clean_body, load_cleaning_rules

ANNOTATION_VERSION = "f94-trackers-v1"
LABELS = {
    "激活故障": "activation",
    "通用重置": "reset",
    "免费试用": "trial",
    "现有授权续期": "renew",
    "未分类": "unclassified",
}
GROUPS = ("rosetta-group", "support-group")
POST_DATE = re.compile(r"[A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2}:\d{2} [AP]M(?:\s+\(.+\))?")
KEY = re.compile(r"\b(?:C[- ]?\d{4,}|[A-Z0-9]{4,}(?:-[A-Z0-9]{4,}){2,})\b", re.I)
GROUP_FOOTER = ("you received this message because", "to unsubscribe from this group")
PRIOR_MANIFESTS = (
    "poc-candidates.jsonl",
    "needs-review.jsonl",
    "balanced-synthetic-40/current-real-candidate-review-local.jsonl",
    "balanced-synthetic-40/additional-real-sample-review-local.jsonl",
    "balanced-synthetic-40/license-intent-review-local.jsonl",
)


@dataclass(frozen=True)
class AnnotationCase:
    case_id: str
    cluster_id: str
    group: str
    subject: str
    text: str
    category: str
    is_license: bool
    prior_exposure: bool


def _first_post(lines: list[str]) -> tuple[str, str]:
    """Use the opening post as seen on arrival; the export can contain collapsed previews."""
    dates = [
        index
        for index, line in enumerate(lines[:-1])
        if lines[index + 1].strip() == "\ue83a"
        and POST_DATE.fullmatch(unicodedata.normalize("NFKC", line).strip())
    ]
    if not dates:
        return "", "subject_only"
    start = dates[0] + 2
    end = dates[1] - 1 if len(dates) > 1 else len(lines)
    if len(dates) > 1 and lines[end].strip().casefold() in ("unread,", "read,"):
        end -= 1
    while start < end and lines[start].strip() in ("", "\ue15f", "\ue5d4"):
        start += 1
    expanded = start < end and re.match(r"^to(?:\s|$)", lines[start].strip(), re.I)
    if expanded:
        start += 1
    body = []
    for line in lines[start:end]:
        value = line.strip().casefold()
        if value in ("\ue5d3", "\ue15f", "\ue944", "\ue5d4") or value.startswith(GROUP_FOOTER):
            break
        body.append(line)
    return "\n".join(body).strip(), "expanded" if expanded else "preview"


def _previous_sources(root: Path) -> tuple[set[str], list[str]]:
    sources: set[str] = set()
    found = []
    for name in PRIOR_MANIFESTS:
        path = root.parent / "poc-review" / name
        if not path.is_file():
            continue
        found.append(name)
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            row = json.loads(line)
            for item in [row, *row.get("candidates", [])]:
                if item.get("source"):
                    sources.add(item["source"])
    return sources, found


def _group_duplicates(
    cases: list[AnnotationCase], *, min_near_chars: int = MIN_NEAR_CHARS
) -> list[AnnotationCase]:
    """Join matching subjects, exact bodies and all near-body pairs transitively across groups."""
    parents = list(range(len(cases)))

    def representative(i: int) -> int:
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    exact: dict[tuple[str, str], int] = {}
    shingle_sets: list[set[str]] = []
    for i, case in enumerate(cases):
        body = normalize_body(case.text)
        subject = re.sub(r"^(?:(?:re|fw|fwd)\s*:\s*)+", "", normalize_body(case.subject))
        for field, value in (("body", body), ("subject", subject)):
            if value:
                previous = exact.setdefault((field, value), i)
                parents[representative(i)] = representative(previous)
        shingle_sets.append(
            {body[j : j + 5] for j in range(len(body) - 4)}
            if len(body) >= min_near_chars
            else set()
        )
    # A pair with Jaccard >= t must share a member of these prefixes under one global order.
    # Rare-first ordering avoids indexing every common greeting/English character sequence.
    frequency = Counter(item for shingles in shingle_sets for item in shingles)
    index: dict[str, list[int]] = defaultdict(list)
    for i, shingles in enumerate(shingle_sets):
        if not shingles:
            continue
        prefix_len = len(shingles) - math.ceil(NEAR_THRESHOLD * len(shingles)) + 1
        prefix = sorted(shingles, key=lambda s: (frequency[s], s))[:prefix_len]
        for j in {j for key in prefix for j in index[key]}:
            other = shingle_sets[j]
            if min(len(other), len(shingles)) < NEAR_THRESHOLD * max(len(other), len(shingles)):
                continue
            shared = len(shingles & other)
            if shared >= NEAR_THRESHOLD * (len(shingles) + len(other) - shared):
                parents[representative(i)] = representative(j)
        for key in prefix:
            index[key].append(i)

    members: dict[int, list[AnnotationCase]] = defaultdict(list)
    for i, case in enumerate(cases):
        members[representative(i)].append(case)
    result = []
    for group in members.values():
        key = min(c.case_id for c in group)
        exposed = any(c.prior_exposure for c in group)
        result.extend(replace(c, cluster_id=key, prior_exposure=exposed) for c in group)
    return sorted(result, key=lambda c: c.case_id)


def load_annotations(root: Path) -> tuple[list[AnnotationCase], dict]:
    """Resolve and verify workbook hyperlinks, preserving the explicit coarse flag on each row."""
    from openpyxl import load_workbook  # Optional offline evaluation dependency.

    root = root.resolve()
    rules = load_cleaning_rules(DEFAULT_RULES_FILE)
    previous, manifests = _previous_sources(root)
    cases = []
    raw_labels = Counter()
    body_types = Counter()
    groups = Counter()
    sources = set()
    seen_ids = set()
    blanks = 0
    for group in GROUPS:
        book = load_workbook(root / f"{group}-tracker.xlsx", data_only=True)
        try:
            rows = iter(book["人工标注"].rows)
            header = [c.value for c in next(rows)]
            columns = [
                header.index(name)
                for name in ("组别", "邮件主题", "是否为 License", "细类", "原邮件")
            ]
            for row_no, row in enumerate(rows, 2):
                g, title, flag, fine, ref = (row[c] for c in columns)
                where = f"{group} tracker row {row_no}"
                if g.value != group or ref.hyperlink is None:
                    raise ValueError(f"{where}: invalid group or missing source")
                path = (root / unquote(ref.hyperlink.target)).resolve()
                if not path.is_relative_to(root / group) or path.suffix.lower() != ".txt":
                    raise ValueError(f"{where}: invalid source path")
                if not path.is_file():
                    raise ValueError(f"{where}: missing source file")
                relative = path.relative_to(root).as_posix()
                lines = path.read_text(encoding="utf-8-sig").splitlines()
                if (
                    len(lines) < 2
                    or lines[0] != f"Subject: {title.value}"
                    or not lines[1].startswith("URL: ")
                    or not lines[1][5:].strip()
                ):
                    raise ValueError(f"{where}: source header mismatch")
                # Compatible with earlier candidate manifests, which hash the export thread ID.
                case_id = digest(digest(lines[1][5:].strip())[:20])
                if case_id in seen_ids or relative in sources:
                    raise ValueError(f"{where}: duplicate conversation")
                seen_ids.add(case_id)
                sources.add(relative)
                groups[group] += 1
                if flag.value is None and fine.value is None:
                    blanks += 1
                    continue
                if flag.value not in ("是", "否") or not fine.value:
                    raise ValueError(f"{where}: incomplete annotation")
                is_license = flag.value == "是"
                if is_license and fine.value not in LABELS:
                    raise ValueError(f"{where}: unknown License subtype")
                category = LABELS[fine.value] if is_license else "unclassified"
                raw_labels[f"{flag.value}/{fine.value}"] += 1
                body, kind = _first_post(lines)
                text = KEY.sub("[ID]", _minimize(clean_body(body, None, rules).text))[:2000]
                subject = KEY.sub("[ID]", _minimize(title.value))
                body_types[kind if text else "subject_only"] += 1
                cases.append(
                    AnnotationCase(
                        case_id,
                        case_id,
                        group,
                        subject,
                        text,
                        category,
                        is_license,
                        relative in previous,
                    )
                )
        finally:
            book.close()
    exports = {
        f.relative_to(root).as_posix() for g in GROUPS for f in (root / g).glob("????-??/*.txt")
    }
    grouped = _group_duplicates(cases)
    cleaning_hash = digest(DEFAULT_RULES_FILE.read_text(encoding="utf-8"))
    return grouped, {
        "version": ANNOTATION_VERSION,
        "rows_by_group": dict(groups),
        "matched_sources": len(sources),
        "untracked_exports": len(exports - sources),
        "blank_annotations": blanks,
        "raw_labels": dict(raw_labels),
        "body_inputs": dict(body_types),
        "categories": dict(Counter(c.category for c in grouped)),
        "independent_clusters": len({c.cluster_id for c in grouped}),
        "prior_manifests": manifests,
        "directly_exposed": sum(c.prior_exposure for c in cases),
        "cluster_exposed": sum(c.prior_exposure for c in grouped),
        "han_in_input": sum(
            bool(re.search(r"[\u3400-\u9fff]", c.subject + c.text)) for c in grouped
        ),
        "cleaning_hash": cleaning_hash,
        "input_version": fingerprint(
            [ANNOTATION_VERSION, cleaning_hash, [vars(c) for c in grouped]]
        ),
    }
