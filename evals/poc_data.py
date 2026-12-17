"""Prepare immutable, conversation-level input for the offline classifier PoC."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from importlib import import_module
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.learning.isolation import body_fingerprint, digest, duplicate_reason
from app.learning.redaction import RedactionPolicy
from app.llm.base import CategoryInput
from app.pipeline.cleaning import DEFAULT_RULES_FILE, CleaningRules, clean_body, load_cleaning_rules

DataKind = Literal["exploratory", "confirmed", "synthetic"]
Split = Literal["exploratory", "tuning", "holdout"]
SPLIT_VERSION = "poc-stratified-v1"
EXPLICIT_SYNTHETIC_SPLIT_VERSION = "poc-explicit-synthetic-v1"
REDACTION = RedactionPolicy()
REVIEW_CODE = "__review__"
URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
LICENSE_ID = re.compile(
    r"(\b(?:license key|serial number|invoice\s*(?:#|number|no\.?))\s*[:#]?\s*)"
    r"(?=[a-z0-9_-]*\d)[a-z0-9_-]{4,}",
    re.IGNORECASE,
)


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    thread_id: str
    category: str
    subject: str
    text: str
    split: Split


class Dataset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: DataKind
    categories: tuple[CategoryInput, ...]
    cases: tuple[Case, ...]
    cleaning_hash: str
    redaction_version: str
    split_version: str = SPLIT_VERSION

    @property
    def version(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


def fingerprint(data: object) -> str:
    return digest(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as staging:
        temporary = Path(staging) / path.name
        temporary.write_text(
            json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)


def load_catalog(path: Path | None) -> tuple[CategoryInput, ...]:
    if path is None:
        # The seed migration defines the initial bilingual category catalog.
        seed = import_module(
            "app.models.migrations.versions.20261109_710810a96784_add_category_and_priority_rule"
        )
        categories = tuple(
            CategoryInput(code=code, name=name, description=en, description_zh=zh)
            for code, name, en, zh in seed.CATEGORIES
        )
    else:
        categories = tuple(
            CategoryInput.model_validate(item)
            for item in json.loads(path.read_text(encoding="utf-8-sig"))
        )
    codes = [category.code for category in categories]
    if len(codes) < 2 or len(codes) != len(set(codes)) or any(not code.strip() for code in codes):
        raise ValueError("catalog must contain at least two distinct, nonempty category codes")
    if REVIEW_CODE in codes:
        raise ValueError("catalog uses the reserved review code")
    return categories


def _source_text(row: dict, source_root: Path | None) -> tuple[str, str]:
    if "source" not in row:
        return row.get("subject", ""), row["text"]
    if source_root is None:
        raise ValueError("--source-root is required for source references")
    source = (source_root / row["source"]).resolve()
    if not source.is_relative_to(source_root.resolve()):
        raise ValueError("source reference must stay under --source-root")
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    start, end = row["body_lines"]
    if (
        type(start) is not int
        or type(end) is not int
        or not 2 <= start <= end <= len(lines)
        or not lines[0].startswith("Subject:")
    ):
        raise ValueError("invalid source body lines")
    text = "\n".join(lines[start - 1 : end])
    if "body_fingerprint" in row:
        normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
        if row["body_fingerprint"] != digest(normalized):
            raise ValueError("source body no longer matches the reviewed fingerprint")
    return lines[0].removeprefix("Subject:").strip(), text


def _minimize(value: str) -> str:
    return LICENSE_ID.sub(r"\1[ID]", URL.sub("[URL]", REDACTION.redact(value)))


def _case(row: dict, kind: DataKind, source_root: Path | None, rules: CleaningRules) -> Case:
    if kind == "confirmed" and row.get("review_status") != "confirmed":
        raise ValueError(
            "confirmed datasets require reviewed labels; use exploratory for candidates"
        )
    identifier = row["case_id"]
    thread = row.get("thread_id", identifier)
    if not all(isinstance(value, str) and value.strip() for value in (identifier, thread)):
        raise ValueError("case_id and thread_id must be nonempty strings")
    subject, text = _source_text(row, source_root)
    # Groups exports prepend a rendered recipient line to customer posts.
    lines = text.splitlines()
    if lines and lines[0].startswith("to ") and "source" in row:
        text = "\n".join(lines[1:])
    return Case(
        case_id=digest(identifier),
        thread_id=digest(thread),
        category=row["category"],
        subject=_minimize(subject),
        text=_minimize(clean_body(text, None, rules).text),
        split="exploratory" if kind == "exploratory" else "tuning",
    )


def _check_cases(cases: list[Case], categories: tuple[CategoryInput, ...]) -> None:
    labels = {category.code for category in categories}
    if not cases:
        raise ValueError("manifest has no cases")
    if {case.category for case in cases} - labels:
        raise ValueError("manifest uses a category outside the catalog")
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("duplicate case ID")
    if len({case.thread_id for case in cases}) != len(cases):
        raise ValueError("the same conversation appears more than once")
    fingerprints = []
    for case in cases:
        body = body_fingerprint(case.text)
        if body is None:
            raise ValueError(f"case {case.case_id[:12]} has no cleaned body")
        fingerprints.append(
            {"message_ids": [], "gmail_threads": [], "message_keys": [], "bodies": [body]}
        )
    for (left, left_fingerprints), (right, right_fingerprints) in combinations(
        zip(cases, fingerprints, strict=True), 2
    ):
        reason = duplicate_reason(left_fingerprints, right_fingerprints)
        if reason:
            raise ValueError(f"{reason} in cases {left.case_id[:12]} and {right.case_id[:12]}")


def prepare_dataset(
    manifest: Path,
    *,
    kind: DataKind,
    catalog: Path | None = None,
    source_root: Path | None = None,
    cleaning: Path = DEFAULT_RULES_FILE,
) -> Dataset:
    rules = load_cleaning_rules(cleaning)
    categories = load_catalog(catalog)
    cases = []
    provided_splits = []
    for number, line in enumerate(manifest.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            cases.append(_case(row, kind, source_root, rules))
            if kind == "synthetic":
                provided_splits.append(row.get("split"))
        except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
            # Input exceptions can quote the email or a source filename.
            message = str(exc) if type(exc) is ValueError else type(exc).__name__
            raise ValueError(f"manifest line {number}: {message}") from None
    _check_cases(cases, categories)
    split_version = SPLIT_VERSION
    if any(split is not None for split in provided_splits):
        if any(split not in ("tuning", "holdout") for split in provided_splits):
            raise ValueError("explicit synthetic splits require tuning or holdout on every row")
        cases = [
            case.model_copy(update={"split": split})
            for case, split in zip(cases, provided_splits, strict=True)
        ]
        split_version = EXPLICIT_SYNTHETIC_SPLIT_VERSION
    elif kind != "exploratory":
        by_category: dict[str, list[Case]] = defaultdict(list)
        for case in cases:
            by_category[case.category].append(case)
        holdout = set()
        for label, members in by_category.items():
            if len(members) >= 2:
                ranked = sorted(
                    members, key=lambda c: digest(f"{SPLIT_VERSION}:{label}:{c.case_id}")
                )
                holdout.update(c.case_id for c in ranked[: max(1, len(members) // 5)])
        cases = [
            case.model_copy(update={"split": "holdout"}) if case.case_id in holdout else case
            for case in cases
        ]
    return Dataset(
        kind=kind,
        categories=categories,
        cases=tuple(sorted(cases, key=lambda c: c.case_id)),
        cleaning_hash=digest(cleaning.read_text(encoding="utf-8")),
        redaction_version=REDACTION.version,
        split_version=split_version,
    )


def load_dataset(path: Path) -> Dataset:
    data = json.loads(path.read_text(encoding="utf-8"))
    version = data.pop("version", None)
    dataset = Dataset.model_validate(data)
    if version != dataset.version:
        raise ValueError("frozen dataset hash mismatch")
    return dataset
