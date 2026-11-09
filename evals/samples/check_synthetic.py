"""Integrity check for the synthetic sample set.

Verifies that every sample file parses, that the manifest and the files correspond
one to one, and that the manifest's expectations are consistent with the headers.
Standard library only, so it can run without the API environment.

Usage: python evals/samples/check_synthetic.py [SAMPLES_DIR]
"""

from __future__ import annotations

import json
import mailbox
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser, BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_ROOT = Path(__file__).resolve().parent / "synthetic"
MANIFEST = "manifest.json"
SAMPLE_SUFFIXES = {".eml", ".mbox"}
SYNTHETIC_HEADER = "X-Synthetic-Sample"

BUSINESS_CATEGORIES = (
    "tech_support_others_desktop",
    "tech_support_others_enterprise",
    "tech_support_reset",
    "tech_support_activation",
    "tech_support_others_app",
    "invoice_extend",
    "invoice_new",
    "inquiry",
    "free_trial_new",
    "quote_extend",
    "quote_new",
    "demo",
)
UNCLASSIFIED = "unclassified"
CATEGORY_CODES = (*BUSINESS_CATEGORIES, UNCLASSIFIED)
MIN_SAMPLES_PER_CATEGORY = 2

SENDER_KINDS = {"customer", "internal"}
GROUP_MATCHES = {"list_id", "to_cc", None}
THREAD_STATUSES = {"new", "in_progress", "replied", "reopened"}
FILTER_RULES: dict[str, set[str | None]] = {
    "keep": {None, "allowed_domain", "allowed_sender"},
    "marketing": {"list_unsubscribe_bulk", "blocked_domain", "blocked_keyword", "blocked_sender"},
    "system_notification": {"bounce", "auto_submitted", "out_of_office"},
    "loop": {"digest_header", "digest_sender"},
}
REQUIRED_FEATURES = {
    "multi_group_duplicate",
    "multi_message_thread",
    "internal_reply",
    "reopened",
    "out_of_order",
    "quoted_history",
    "signature",
    "disclaimer",
    "encoded_subject",
    "gb2312",
    "base64_body",
    "quoted_printable_body",
    "html_only",
    "multipart_alternative",
    "attachment",
    "mbox",
    "missing_message_id",
    "missing_parent",
    "unknown_group",
    "to_cc_group",
    "allowlisted_bulk",
    "business_day_boundary",
    "utc_date_differs",
}


class Sample:
    def __init__(self, entry: dict[str, Any], data: bytes) -> None:
        self.entry = entry
        self.msg: EmailMessage = BytesParser(policy=policy.default).parsebytes(data)
        self.raw_headers = BytesHeaderParser(policy=policy.compat32).parsebytes(data)
        self.label = entry["file"] + (f"#{entry['index']}" if "index" in entry else "")
        senders = addresses(self.msg, "From")
        self.from_address = senders[0] if senders else ""
        self.from_domain = self.from_address.rpartition("@")[2]


def addresses(msg: EmailMessage, *headers: str) -> list[str]:
    values = [str(v) for h in headers for v in msg.get_all(h, [])]
    return [addr.lower() for _, addr in getaddresses(values) if addr]


def message_ids(value: str | None) -> list[str]:
    return [f"<{part.strip('<>')}>" for part in (value or "").split() if part.strip("<>")]


def has_part(msg: EmailMessage, content_type: str) -> bool:
    return any(
        part.get_content_type() == content_type and not part.is_attachment() for part in msg.walk()
    )


FEATURE_CHECKS: dict[str, Callable[[Sample], bool]] = {
    "missing_message_id": lambda s: s.msg["Message-ID"] is None,
    "html_only": lambda s: has_part(s.msg, "text/html") and not has_part(s.msg, "text/plain"),
    "attachment": lambda s: any(part.get_filename() for part in s.msg.iter_attachments()),
    "encoded_subject": lambda s: "=?" in str(s.raw_headers.get("Subject", "")),
    "multipart_alternative": lambda s: s.msg.get_content_type() == "multipart/alternative",
    "to_cc_group": lambda s: s.entry["group_match"] == "to_cc",
    "unknown_group": lambda s: not s.entry["groups"],
    "internal_reply": lambda s: (
        s.entry["sender_kind"] == "internal" and s.entry["filter"] == "keep"
    ),
}


def load_samples(root: Path, manifest: dict[str, Any], errors: list[str]) -> list[Sample]:
    entries = manifest.get("messages", [])
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        by_file[entry["file"]].append(entry)

    on_disk = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.suffix in SAMPLE_SUFFIXES
    }
    for name in sorted(on_disk - by_file.keys()):
        errors.append(f"{name}: file is not listed in the manifest")
    for name in sorted(by_file.keys() - on_disk):
        errors.append(f"{name}: listed in the manifest but missing on disk")

    samples: list[Sample] = []
    for name in sorted(by_file.keys() & on_disk):
        path = root / name
        if path.suffix == ".mbox":
            box = mailbox.mbox(path, create=False)
            try:
                raws = [box.get_bytes(key) for key in box.iterkeys()]
            finally:
                box.close()
            listed = sorted(e.get("index", -1) for e in by_file[name])
            if listed != list(range(len(raws))):
                errors.append(f"{name}: manifest indexes {listed} != {len(raws)} messages in mbox")
                continue
            samples += [Sample(e, raws[e["index"]]) for e in by_file[name]]
        else:
            if len(by_file[name]) != 1 or "index" in by_file[name][0]:
                errors.append(f"{name}: an .eml file must have exactly one entry without index")
                continue
            samples.append(Sample(by_file[name][0], path.read_bytes()))
    return samples


def check_message(sample: Sample, config: dict[str, Any], errors: list[str]) -> None:
    msg, entry = sample.msg, sample.entry

    def fail(text: str) -> None:
        errors.append(f"{sample.label}: {text}")

    for part in msg.walk():
        if part.defects:
            fail(f"parse defects {[type(d).__name__ for d in part.defects]}")
    if str(msg.get(SYNTHETIC_HEADER, "")).strip().lower() != "true":
        fail(f"missing {SYNTHETIC_HEADER}: true")

    message_id = msg["Message-ID"]
    if (str(message_id).strip() if message_id else None) != entry["message_id"]:
        fail(f"Message-ID {message_id!r} != manifest {entry['message_id']!r}")
    if str(msg.get("Subject", "")) != entry["subject"]:
        fail(f"decoded subject {str(msg.get('Subject', ''))!r} != manifest {entry['subject']!r}")

    try:
        sent_at = parsedate_to_datetime(str(msg["Date"]))
    except (TypeError, ValueError):
        fail(f"unparseable Date {msg['Date']!r}")
    else:
        if sent_at.tzinfo is None:
            fail("Date has no time zone")
        else:
            local_date = sent_at.astimezone(ZoneInfo(config["timezone"])).date()
            if local_date.isoformat() != entry["business_date"]:
                fail(f"business date {local_date} != manifest {entry['business_date']}")
            utc_differs = sent_at.astimezone(UTC).date() != local_date
            if utc_differs != ("utc_date_differs" in entry["features"]):
                fail(f"utc_date_differs feature should be {utc_differs}")

    body = msg.get_body(preferencelist=("plain", "html"))
    if body is None or not body.get_content().strip():
        fail("no readable text or HTML body")

    domain = sample.from_domain
    kind = "internal" if domain in config["company_domains"] else "customer"
    if entry["sender_kind"] not in SENDER_KINDS or entry["sender_kind"] != kind:
        fail(f"sender_kind {entry['sender_kind']!r}, sender domain implies {kind!r}")

    check_groups(sample, config, fail)
    check_filter(sample, config, fail)

    for feature, predicate in FEATURE_CHECKS.items():
        if predicate(sample) != (feature in entry["features"]):
            fail(f"feature {feature!r} should be {'present' if predicate(sample) else 'absent'}")


def check_groups(sample: Sample, config: dict[str, Any], fail: Callable[[str], None]) -> None:
    by_list_id = {g["list_id"]: g["address"] for g in config["groups"]}
    group_addresses = {g["address"] for g in config["groups"]}
    list_id = str(sample.msg.get("List-Id", "")).strip()
    list_id = list_id[list_id.rfind("<") + 1 : list_id.rfind(">")] if "<" in list_id else list_id

    if list_id in by_list_id:
        expected, match = [by_list_id[list_id]], "list_id"
    else:
        expected = sorted(group_addresses & set(addresses(sample.msg, "To", "Cc")))
        match = "to_cc" if expected else None
    if sample.entry["groups"] != expected or sample.entry["group_match"] != match:
        fail(
            f"groups {sample.entry['groups']} via {sample.entry['group_match']!r}, "
            f"headers imply {expected} via {match!r}"
        )


def check_filter(sample: Sample, config: dict[str, Any], fail: Callable[[str], None]) -> None:
    entry, msg = sample.entry, sample.msg
    result, rule = entry["filter"], entry["filter_rule"]
    if rule not in FILTER_RULES.get(result, set()):
        fail(f"filter {result!r} with rule {rule!r} is not a valid combination")
        return

    filters = config["filters"]
    is_loop = config["digest_header"] in msg or sample.from_address == config["digest_sender"]
    if is_loop != (result == "loop"):
        fail(f"loop detection says {is_loop}, manifest filter is {result!r}")
    if (entry["thread"] is None) != (result == "loop"):
        fail("dropped loop messages must have no thread, all others must have one")

    evidence: dict[str | None, Callable[[], bool]] = {
        "digest_header": lambda: config["digest_header"] in msg,
        "digest_sender": lambda: sample.from_address == config["digest_sender"],
        "allowed_domain": lambda: sample.from_domain in filters["allowed_domains"],
        "allowed_sender": lambda: sample.from_address in filters["allowed_senders"],
        "blocked_domain": lambda: sample.from_domain in filters["blocked_domains"],
        "blocked_sender": lambda: sample.from_address in filters["blocked_senders"],
        "blocked_keyword": lambda: any(k in entry["subject"] for k in filters["blocked_keywords"]),
        "list_unsubscribe_bulk": lambda: (
            "List-Unsubscribe" in msg and str(msg.get("Precedence", "")).lower() == "bulk"
        ),
        "bounce": lambda: (
            sample.from_address.startswith("mailer-daemon@")
            or msg.get_content_type() == "multipart/report"
        ),
        "auto_submitted": lambda: str(msg.get("Auto-Submitted", "")).lower() == "auto-replied",
    }
    if rule in evidence and not evidence[rule]():
        fail(f"headers do not support filter rule {rule!r}")


def check_relations(samples: list[Sample], manifest: dict[str, Any], errors: list[str]) -> None:
    by_label = {s.entry["file"]: s for s in samples if "index" not in s.entry}
    by_id: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        if s.entry["message_id"]:
            by_id[s.entry["message_id"]].append(s)

    for message_id, copies in by_id.items():
        originals = [s for s in copies if "duplicate_of" not in s.entry]
        if len(originals) != 1:
            errors.append(f"{message_id}: needs exactly one entry without duplicate_of")
        for s in copies:
            is_dup = len(copies) > 1
            if is_dup != ("multi_group_duplicate" in s.entry["features"]):
                errors.append(f"{s.label}: multi_group_duplicate should be {is_dup}")

    for s in samples:
        target_name = s.entry.get("duplicate_of")
        if target_name is None:
            continue
        target = by_label.get(target_name)
        if target is None or target.entry["message_id"] != s.entry["message_id"]:
            errors.append(f"{s.label}: duplicate_of {target_name!r} has a different Message-ID")
        elif target.entry["thread"] != s.entry["thread"]:
            errors.append(f"{s.label}: duplicate is in a different thread than {target_name}")

    for s in samples:
        parents = message_ids(s.msg.get("In-Reply-To")) + message_ids(s.msg.get("References"))
        known = [p for p in parents if p in by_id]
        for parent in known:
            if by_id[parent][0].entry["thread"] != s.entry["thread"]:
                errors.append(f"{s.label}: replies to {parent} but is in a different thread")
        missing = bool(parents) and not known
        if missing != ("missing_parent" in s.entry["features"]):
            errors.append(f"{s.label}: missing_parent should be {missing}")

    check_threads(samples, manifest.get("threads", {}), errors)

    seen_features = {f for s in samples for f in s.entry["features"]}
    for feature in sorted(REQUIRED_FEATURES - seen_features):
        errors.append(f"manifest: no sample covers feature {feature!r}")
    seen_rules = {(s.entry["filter"], s.entry["filter_rule"]) for s in samples}
    for result, rules in FILTER_RULES.items():
        for rule in sorted(r for r in rules if r and r != "allowed_sender"):
            if (result, rule) not in seen_rules:
                errors.append(f"manifest: no sample covers filter rule {result}/{rule}")


def check_threads(samples: list[Sample], threads: dict[str, Any], errors: list[str]) -> None:
    members: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        if s.entry["thread"] is not None:
            members[s.entry["thread"]].append(s)

    for key in sorted(members.keys() - threads.keys()):
        errors.append(f"thread {key!r}: used by messages but not defined")
    for key in sorted(threads.keys() - members.keys()):
        errors.append(f"thread {key!r}: defined but no message belongs to it")

    customer_threads: Counter[str] = Counter()
    for key in sorted(members.keys() & threads.keys()):
        thread, msgs = threads[key], members[key]
        category = thread["category"]
        kept = [s for s in msgs if s.entry["filter"] == "keep"]
        if category is not None and category not in CATEGORY_CODES:
            errors.append(f"thread {key!r}: unknown category {category!r}")
        if (category is None) != (not kept):
            errors.append(
                f"thread {key!r}: category must be null exactly when all mail is excluded"
            )
        if thread["status"] not in THREAD_STATUSES:
            errors.append(f"thread {key!r}: unknown status {thread['status']!r}")
        groups = sorted({g for s in msgs for g in s.entry["groups"]})
        if thread["groups"] != groups:
            errors.append(f"thread {key!r}: groups {thread['groups']} != message groups {groups}")
        distinct = {s.entry["message_id"] or s.label for s in msgs}
        if len(distinct) > 1 and not any(
            "multi_message_thread" in s.entry["features"] for s in msgs
        ):
            errors.append(f"thread {key!r}: has several messages but no multi_message_thread")
        if category and any(s.entry["sender_kind"] == "customer" for s in kept):
            customer_threads[category] += 1

    for code in BUSINESS_CATEGORIES:
        if customer_threads[code] < MIN_SAMPLES_PER_CATEGORY:
            errors.append(
                f"category {code!r}: {customer_threads[code]} threads, "
                f"need at least {MIN_SAMPLES_PER_CATEGORY}"
            )
    if customer_threads[UNCLASSIFIED] < 1:
        errors.append(f"category {UNCLASSIFIED!r}: no sample")


def check(root: Path = DEFAULT_ROOT) -> list[str]:
    errors: list[str] = []
    manifest_path = root / MANIFEST
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{manifest_path}: cannot load manifest ({exc})"]
    if manifest.get("synthetic") is not True:
        errors.append(f'{MANIFEST}: must declare "synthetic": true')

    samples = load_samples(root, manifest, errors)
    for sample in samples:
        check_message(sample, manifest["config"], errors)
    check_relations(samples, manifest, errors)
    return errors


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else DEFAULT_ROOT
    errors = check(root)
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        print(f"{len(errors)} problem(s) found in {root}", file=sys.stderr)
        return 1
    print(f"Synthetic samples OK: {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
