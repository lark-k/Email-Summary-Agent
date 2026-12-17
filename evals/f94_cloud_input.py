"""Prepare a shared local/cloud F94 dataset; no model requests are made by this module."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from evals.f94_annotations import KEY, POST_DATE, AnnotationCase, _group_duplicates
from evals.f94_thresholds import DEFAULT_OUTPUT, DEFAULT_SOURCE, check_isolation
from evals.poc_data import _minimize, fingerprint, load_dataset, write_json
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from app.learning.isolation import digest
from app.learning.redaction import EMAIL

VERSION = "f94-controlled-language-v1"
# Static vocabulary, independent of the workbook and its labels. Keep original ordering
# and repetitions. Free text outside this vocabulary becomes an entity placeholder.
VOCABULARY_TEXT = """
a able accepted access account accounts acknowledge activate activated activating activation
activations active additional address admin administrator advice advise after afternoon again
agreement allowed amount an annual annualized annualy another app application applications are
arrange ask asked asking assist assistance attached attachment attachments attempts
authorisation authorised authorization authorize authorized automated automatic automatically
available before below best bill billed billing binding block blocked bound broken browser
business button can cancel cancelled cannot change changed changes check checked checking
clarify click clicking client code codes company complete completed computer computers
concerning concurrent conference configuration confirm confirmation confirmed connect
connection contact contacted contacting contacts continuation continue continuing contract
copy correct correctly cost costs could crashed current currently customer data day days
deactivate deactivated deactivation dear deliver delivery demo demonstration denied department
description desktop details device devices did discount discounting displayed displays
distributor do document documents does doing download downloaded downloading drive during
edition email end ending enquiry enter entered entering enterprise entitlement entitlements
error errors evaluate evaluated evaluating evaluation event exceeded existing experience
experiencing expiration expire expired expires expiry explore extend extended extending
extension failed fails failure feature features fee feedback fees file files first floating
follow following forward forwarded forwarding free functioning fw fwd generate generated get
getting good got had hardware has have having hello help helpful helping hi hope how i id
immediately inactive inbox included incorrect information input inquiry install installation
installed installing institution instruction instructions internet invalid invalidated invoice
invoices invoicing is issue issued issues issuing it key keys kind know known laptop laptops
last legal let licence licences license licensed licensee licenses licensing like limit link
locked log logged login longer look looking lost machine machines mail maintenance manager
manual maximum may me meeting message might migrate migrated migration missing mobile month
months morning my name named need needed needs network new newsletter next no not notice
notification notified now number numbers obtain offer offline old onboarding online open
opening opens option options order organization our page paid password passwords pay paying
payment payments pc pdf period permanent permission permissions permitted personal please
policy portal possible previous price pricing problem problems proceed process processed
processing procurement product products provide provided providing provision provisioning
publishing purchase purchased purchasing quantity quotation quote quotes re reach reached
reaching receipt receive received recipient reference regarding regards register registered
registering registration reinstall reinstallation reinstalled related release released
releasing remaining remove removed removing renew renewal renewals renewed renewing replace
replaced replacement reply request requested requester requesting requests required
requirement reseller reset resets resetting respond response result retry run running sales
says schedule scheduled school screen screenshot seat seats seems send sender sending sent
serial serials server service session setup shared should showing shows sincerely situation
software soon sorry start started starting stated status step steps still stop stopped stuck
study subject submission submitted subscribed subscription subscriptions success successful
successfully support switching system systems tax team technical temporary term terms test
testing text thank thanks the ticket to today tomorrow tool training transfer transferred
transferring trial trialing trialling trials tried troubleshoot troubleshooting try trying
unable unbind unbinding undeliverable university unlock unregister unsubscribe unsuccessful
update updated updates updating urgent urgently use used user users using valid validate
validated validation validity verification verify version viewer walkthrough want wanted wants
was we webinar website week weeks welcome were what when where why will willing wish work
worked working works workstation workstations would year years yes yesterday you your yours
"""
VOCAB = set(ENGLISH_STOP_WORDS) | set(VOCABULARY_TEXT.split())
CHINESE = {
    "无法": "cannot",
    "激活": "activate",
    "注册": "register",
    "失败": "failed",
    "报错": "error",
    "授权": "license",
    "许可": "license",
    "序列号": "serial",
    "密码": "password",
    "密钥": "key",
    "试用": "trial",
    "申请": "request",
    "免费": "free",
    "续费": "renew",
    "续期": "renew",
    "过期": "expired",
    "到期": "expires",
    "重置": "reset",
    "解绑": "unbind",
    "迁移": "migrate",
    "电脑": "computer",
    "设备": "device",
    "发票": "invoice",
    "报价": "quote",
    "采购": "purchase",
    "续约": "renew",
    "安装": "install",
    "换机": "transfer",
    "咨询": "inquiry",
    "如何": "how",
}
MASKS = {
    "ENTITY",
    "PERSON",
    "ORG",
    "EMAIL",
    "PHONE",
    "URL",
    "ACCOUNT",
    "ORDER",
    "ID",
    "NUMBER",
    "DOMAIN",
    "FILE",
    "PATH",
}
MARKER = re.compile(r"\[([A-Z_]+)\]")
TOKENS = re.compile(r"\[[A-Z_]+\]|[\w]+|[.,!?]", re.UNICODE)
GREETING = re.compile(
    r"(?im)^(\s*(?:dear|hi|hello|good morning|good afternoon))\s+[^\n,!:]{1,55}([,!:]|$)"
)
DOMAIN = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b(?:/[^\s]*)?")
CHINESE_PATTERN = re.compile("|".join(sorted(CHINESE, key=len, reverse=True)))
REPO = Path(__file__).resolve().parents[1]
POLICY_QUERY = """
import json
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.core.db import create_db_engine
from app.learning.restrictions import Restrictions
from app.models import MailGroup
with Session(create_db_engine(Settings().database_url)) as s:
    r = Restrictions.load(s)
    data = {k: sorted(getattr(r,k)) for k in ('threads','groups','domains','senders')}
    addresses = s.execute(select(MailGroup.id, MailGroup.address)) if r.groups else []
    data['group_addresses'] = {str(k): v for k, v in addresses}
    print(json.dumps(data))
"""


def _policy():
    try:
        p = subprocess.run(
            ["docker", "compose", "exec", "-T", "api", "python", "-c", POLICY_QUERY],
            cwd=REPO,
            capture_output=True,
            check=True,
            timeout=30,
        )
        return json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError("Could not verify the current project content restrictions") from None


def current_policy_hash():
    return fingerprint(_policy())


def source_metadata(source, ids):
    records = {}
    for path in source.glob("*-group/????-??/*.txt"):
        with path.open(encoding="utf-8-sig") as stream:
            next(stream)
            url = next(stream).removeprefix("URL: ").strip()
            key = digest(digest(url)[:20])
            if key not in ids:
                continue
            lines = stream.read().splitlines()
        parts = urlsplit(url).path.split("/")
        group = ""
        if "a" in parts and "g" in parts:
            group = f"{parts[parts.index('g') + 1]}@{parts[parts.index('a') + 1]}".casefold()
        senders = []
        names = set()
        for i, line in enumerate(lines[:-1]):
            if (
                i < 1
                or lines[i + 1].strip() != "\ue83a"
                or not POST_DATE.fullmatch(unicodedata.normalize("NFKC", line).strip())
            ):
                continue
            idx = i - 2 if lines[i - 1].strip().lower() in ("unread,", "read,") else i - 1
            author = lines[idx]
            senders.append({s.lower() for s in EMAIL.findall(author)})
            name = EMAIL.sub(" ", author)
            names.update(re.findall(r"[^\W\d_]{3,}", name.casefold()))
        if key in records:
            raise ValueError("Ambiguous source thread")
        records[key] = group, senders, names
    if records.keys() != ids:
        raise ValueError("Missing source metadata")
    return records


def restriction_reason(metadata, policy):
    group, senders, _ = metadata
    if policy["threads"]:
        # Google Groups URLs carry no internal Thread.id foreign key.
        return "unresolved_thread_rule"
    if policy["groups"]:
        group_map = policy["group_addresses"]
        if group not in group_map.values():
            return "unresolved_group_rule"
        if any(group_map.get(g) == group for g in policy["groups"]):
            return "restricted_group"
    if policy["domains"] or policy["senders"]:
        if not senders or not all(senders):
            return "unresolved_sender_rule"
        for addresses in senders:
            if any(a in policy["senders"] for a in addresses):
                return "restricted_sender"
            if any(a.rsplit("@", 1)[1] in policy["domains"] for a in addresses):
                return "restricted_domain"
    return None


def safe_text(value, names):
    text = KEY.sub("[ID]", _minimize(value))
    text = DOMAIN.sub("[DOMAIN]", GREETING.sub(r"\1 [PERSON]\2", text))
    text = re.sub(r"(?i)\b(?:rosetta|doublebridge)\b", "[ORG]", text)
    text = re.sub(r"(?i)\b(?:can['’]t|cannot)\b", "cannot", text)
    text = re.sub(r"(?i)n['’]t\b", " not", text)
    text = CHINESE_PATTERN.sub(lambda m: " " + CHINESE[m[0]] + " ", text)
    out = []
    for token in TOKENS.findall(text):
        marker = MARKER.fullmatch(token)
        if marker:
            mapped = token if marker[1] in MASKS else "[ENTITY]"
        elif token.isnumeric():
            mapped = "[NUMBER]"
        elif any(c.isdigit() for c in token):
            mapped = "[ID]"
        elif token.casefold() in names:
            mapped = "[PERSON]"
        elif token.casefold() in VOCAB or token in (".", ",", "!", "?"):
            mapped = token.casefold()
        else:
            mapped = "[ENTITY]"
        if not out or out[-1] != mapped or not mapped.startswith("["):
            out.append(mapped)
    return " ".join(out)


def _check_text(value):
    for token in value.split():
        marker = MARKER.fullmatch(token)
        if not (token in VOCAB or token in (".", ",", "!", "?") or marker and marker[1] in MASKS):
            raise ValueError("Unexpected token in minimized cloud input")


def isolate_projected(cases, splits):
    # The subject field is a digest of the whole projected input. Generic short
    # subject lines alone should never join two otherwise unrelated messages.
    probes = [
        AnnotationCase(
            c.case_id,
            c.case_id,
            "",
            fingerprint([c.subject, c.text]),
            c.text,
            c.category,
            False,
            False,
        )
        for c in cases
    ]
    projected = _group_duplicates(probes, min_near_chars=80)
    old = splits["clusters"]
    parents = {key: key for key in old.values()}

    def representative(k):
        while k != parents[k]:
            parents[k] = parents[parents[k]]
            k = parents[k]
        return k

    for c in projected:
        left, right = representative(old[c.case_id]), representative(old[c.cluster_id])
        parents[max(left, right)] = min(left, right)
    cluster = {c.case_id: representative(old[c.case_id]) for c in cases}
    train_clusters = {cluster[c.case_id] for c in cases if c.split == "tuning"}
    rejected = {
        c.case_id for c in cases if c.split == "holdout" and cluster[c.case_id] in train_clusters
    }
    kept = [c for c in cases if c.case_id not in rejected]
    votes = {}
    for c in kept:
        if c.split == "tuning":
            votes.setdefault(cluster[c.case_id], Counter())[splits["folds"][c.case_id]] += 1
    folds = {
        c.case_id: min(votes[cluster[c.case_id]], key=lambda f: (-votes[cluster[c.case_id]][f], f))
        for c in kept
        if c.split == "tuning"
    }
    audit = {
        "removed_holdout_cases": len(rejected),
        "removed_holdout_original_clusters": len({old[k] for k in rejected}),
        "coalesced_tuning_fold_changes": sum(folds[k] != splits["folds"][k] for k in folds),
        "near_body_min_chars": 80,
        "near_body_5gram_jaccard": 0.85,
    }
    return kept, cluster, folds, audit


def prepare(run_dir, source):
    data = load_dataset(run_dir / "dataset.json")
    splits = json.loads((run_dir / "split.json").read_text(encoding="utf-8"))
    check_isolation(data, splits)
    output = run_dir / "cloud"
    rules = _policy()
    sources = source_metadata(source, {c.case_id for c in data.cases})
    cases = []
    excluded = {}
    for case in data.cases:
        meta = sources[case.case_id]
        reason = restriction_reason(meta, rules)
        if reason:
            excluded[case.case_id] = reason
            continue
        fields = {key: safe_text(getattr(case, key), meta[2]) for key in ("subject", "text")}
        for value in fields.values():
            _check_text(value)
        cases.append(case.model_copy(update=fields))
    eligible_count = len(cases)
    cases, clusters, folds, projection_audit = isolate_projected(cases, splits)
    derived = data.model_copy(
        update={
            "cases": tuple(cases),
            "redaction_version": VERSION,
            "split_version": "f94-projected-v1",
        }
    )
    allowed = {c.case_id for c in cases}
    split = {**splits, "source_dataset_version": data.version, "dataset_version": derived.version}
    split["clusters"] = {k: v for k, v in clusters.items() if k in allowed}
    split["folds"] = folds
    split["mailboxes"] = {k: v for k, v in split["mailboxes"].items() if k in allowed}
    split["projection_audit"] = projection_audit
    split["prior_exposure"] = sorted(set(split["prior_exposure"]) & allowed)
    split["stats"] = {
        s: dict(Counter(c.category for c in cases if c.split == s)) for s in ("tuning", "holdout")
    }
    write_json(
        output / "restrictions-audit.json",
        {
            "source_dataset_version": data.version,
            "policy_hash": fingerprint(rules),
            "rule_counts": {k: len(v) for k, v in rules.items() if k != "group_addresses"},
            "excluded": excluded,
            "eligible": eligible_count,
        },
    )
    split["isolation"] = check_isolation(derived, split)
    write_json(
        output / "dataset.json", {**derived.model_dump(mode="json"), "version": derived.version}
    )
    write_json(output / "split.json", split)
    for s in ("tuning", "holdout"):
        entries = {c.case_id: {"subject": c.subject, "body": c.text} for c in cases if c.split == s}
        write_json(
            output / f"cloud-inputs-{s}.json",
            {
                "dataset_version": derived.version,
                "split": s,
                "version": VERSION,
                "source_dataset_version": data.version,
                "policy_hash": fingerprint(rules),
                "payload_hash": fingerprint(entries),
                "cases": entries,
            },
        )
    return {
        "source": data.version,
        "dataset": derived.version,
        "eligible": len(cases),
        "excluded": len(excluded),
        "counts": split["stats"],
    }


def load_cloud_inputs(path: Path, dataset_version: str, split: str):
    if split not in ("tuning", "holdout") or path.name != f"cloud-inputs-{split}.json":
        raise ValueError("Invalid minimized input registration")
    registry = json.loads(path.read_text(encoding="utf-8"))
    if (registry["split"], registry["dataset_version"], registry["version"]) != (
        split,
        dataset_version,
        VERSION,
    ) or registry["policy_hash"] != current_policy_hash():
        raise ValueError("Minimized inputs or content restrictions have changed")
    dataset = load_dataset(path.parent / "dataset.json")
    expected = {
        c.case_id: {"subject": c.subject, "body": c.text} for c in dataset.cases if c.split == split
    }
    if (
        dataset.version != dataset_version
        or dataset.redaction_version != VERSION
        or registry["cases"] != expected
        or registry["payload_hash"] != fingerprint(expected)
    ):
        raise ValueError("Registration or payload integrity mismatch")
    for fields in expected.values():
        for value in fields.values():
            _check_text(value)
    return {k: (v["subject"], v["body"]) for k, v in expected.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    args = parser.parse_args()
    print(json.dumps(prepare(args.run_dir, args.source)))
