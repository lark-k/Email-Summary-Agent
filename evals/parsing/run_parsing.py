"""Parsing regression cases: a raw email plus the expected cleaned result.

Each case is `cases/<name>.eml` next to `cases/<name>.expected.json`. A case passes when
parsing and cleaning the email gives exactly the expected text, signature and attachment
names. Needs the API package, so run it from apps/api with its environment active.

`--update` writes the current output as the expected result (keeping the note) so a new
case can be added; review the change with git diff before committing it.

Usage: python ../../evals/parsing/run_parsing.py [--rules FILE] [--update] [NAME ...]
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.connectors.mime import MessageParseError, parse_message
from app.pipeline.cleaning import CleaningRules, CleaningRulesError, clean_body, load_cleaning_rules

CASES_DIR = Path(__file__).resolve().parent / "cases"
EMAIL_SUFFIX = ".eml"
EXPECTED_SUFFIX = ".expected.json"
FIELDS = ("text", "signature", "attachments")
KEYS = ("note", *FIELDS)


class CaseError(ValueError):
    """The case files cannot be read."""


@dataclass(frozen=True)
class Case:
    name: str
    email: Path

    @property
    def expected_path(self) -> Path:
        return self.email.with_name(self.name + EXPECTED_SUFFIX)


def find_cases(root: Path = CASES_DIR) -> tuple[list[Case], list[str]]:
    """All cases under root, and problems with files that belong to no case."""
    emails = {p.name.removesuffix(EMAIL_SUFFIX): p for p in root.glob("*" + EMAIL_SUFFIX)}
    expected = {p.name.removesuffix(EXPECTED_SUFFIX) for p in root.glob("*" + EXPECTED_SUFFIX)}
    problems = [
        f"{name}: {name}{EXPECTED_SUFFIX} has no {name}{EMAIL_SUFFIX}"
        for name in sorted(expected - emails.keys())
    ]
    return [Case(name, emails[name]) for name in sorted(emails)], problems


def load_expected(case: Case) -> dict[str, Any]:
    path = case.expected_path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CaseError(f"{case.name}: missing {path.name}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaseError(f"{case.name}: cannot read {path.name} ({exc})") from exc
    if not isinstance(data, dict):
        raise CaseError(f"{case.name}: {path.name} must hold an object")
    missing = [key for key in KEYS if key not in data]
    unknown = sorted(data.keys() - set(KEYS))
    if missing or unknown:
        raise CaseError(f"{case.name}: missing keys {missing}, unknown keys {unknown}")
    if not isinstance(data["note"], str) or not data["note"].strip():
        raise CaseError(f"{case.name}: note must say what the case covers")
    if not isinstance(data["text"], str):
        raise CaseError(f"{case.name}: text must be a string")
    if data["signature"] is not None and not isinstance(data["signature"], str):
        raise CaseError(f"{case.name}: signature must be a string or null")
    attachments = data["attachments"]
    if not isinstance(attachments, list) or not all(isinstance(a, str) for a in attachments):
        raise CaseError(f"{case.name}: attachments must be an array of strings")
    return data


def actual(case: Case, rules: CleaningRules) -> dict[str, Any]:
    try:
        message = parse_message(case.email.read_bytes(), source_ref=case.email.name)
    except (OSError, MessageParseError) as exc:
        raise CaseError(f"{case.name}: cannot parse {case.email.name} ({exc})") from exc
    cleaned = clean_body(message.body_text, message.body_html, rules)
    return {
        "text": cleaned.text,
        "signature": cleaned.signature,
        "attachments": list(message.attachment_names),
    }


def _diff(field: str, expected: Any, got: Any) -> list[str]:
    if isinstance(expected, str) and isinstance(got, str):
        lines = difflib.unified_diff(
            expected.splitlines(), got.splitlines(), "expected", "actual", lineterm=""
        )
        return [f"{field} differs:", *(f"  {line}" for line in lines)]
    return [f"{field}: expected {expected!r}, got {got!r}"]


def check(case: Case, rules: CleaningRules) -> list[str]:
    """Differences between the expected and the actual result, empty when the case passes."""
    try:
        expected = load_expected(case)
        got = actual(case, rules)
    except CaseError as exc:
        return [str(exc)]
    problems: list[str] = []
    for field in FIELDS:
        if expected[field] != got[field]:
            problems += [
                f"{case.name}: {line}" for line in _diff(field, expected[field], got[field])
            ]
    return problems


def update(case: Case, rules: CleaningRules) -> bool:
    """Write the actual result as the expected one; True when the file changed."""
    path = case.expected_path
    try:
        old = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        old = None
    try:
        note = json.loads(old).get("note", "") if old else ""
    except (json.JSONDecodeError, AttributeError):
        note = ""
    data = {"note": note, **actual(case, rules)}
    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if new == old:
        return False
    path.write_text(new, encoding="utf-8")
    return True


def main(argv: list[str] | None = None, root: Path = CASES_DIR) -> int:
    parser = argparse.ArgumentParser(description="Run the parsing regression cases.")
    parser.add_argument("names", nargs="*", metavar="NAME", help="only run these cases")
    parser.add_argument("--rules", type=Path, help="cleaning rules file (default: built in)")
    parser.add_argument("--update", action="store_true", help="rewrite the expected results")
    args = parser.parse_args(argv)

    try:
        rules = load_cleaning_rules(args.rules)
    except CleaningRulesError as exc:
        print(exc, file=sys.stderr)
        return 1
    cases, problems = find_cases(root)
    by_name = {case.name: case for case in cases}
    problems += [f"{name}: no such case" for name in args.names if name not in by_name]
    selected = [by_name[n] for n in args.names if n in by_name] if args.names else cases

    for case in selected:
        if args.update:
            try:
                if update(case, rules):
                    print(f"updated {case.expected_path.name}")
            except CaseError as exc:
                problems.append(str(exc))
                continue
        problems += check(case, rules)

    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"{len(problems)} problem(s) in {root}", file=sys.stderr)
        return 1
    if not selected:
        print(f"no parsing cases in {root}", file=sys.stderr)
        return 1
    print(f"{len(selected)} parsing case(s) OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
