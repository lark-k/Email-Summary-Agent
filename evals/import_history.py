"""Read the private trackers locally. Only IDs, labels and aggregate evidence enter the API."""

import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path
from urllib.parse import unquote

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
LICENSE = {
    "激活故障": "activation",
    "通用重置": "reset",
    "免费试用": "trial",
    "现有授权续期": "renew",
    "未分类": "unclassified",
}
# Tracker spelling, experiment spelling and platform code. The branches are independent.
PLATFORM = [
    ("Tech support(Others-Desktop)", "桌面支持", "tech_support_others_desktop"),
    ("Tech support(Others-Enterprise)", "企业支持", "tech_support_others_enterprise"),
    ("Tech support(reset)", "重置", "tech_support_reset"),
    ("Tech support(Activation)", "激活", "tech_support_activation"),
    ("Tech support(Others-App)", "移动支持", "tech_support_others_app"),
    ("Invoice( Extend)", "续费发票", "invoice_extend"),
    ("Invoice( New)", "新购发票", "invoice_new"),
    ("Inquiry", "一般咨询", "inquiry"),
    ("Free Trial( New)", "免费试用", "free_trial_new"),
    ("Quote( Extend)", "续费报价", "quote_extend"),
    ("Quote( New)", "新购报价", "quote_new"),
    ("Demo", "产品演示", "demo"),
    ("未分类", "未分类", "unclassified"),
]
TRACKER = {label: code for label, _, code in PLATFORM}
CSV = {label: code for _, label, code in PLATFORM}


def sha(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_id(base, group, cell, subject):
    link = cell.hyperlink
    if not link or not link.target:
        raise ValueError("Missing local archive reference")
    relative = Path(unquote(link.target))
    if relative.anchor or ".." in relative.parts:
        raise ValueError("Invalid archive reference")
    path = (base / relative).resolve()
    allowed = (base / group).resolve()
    if (
        path.suffix != ".txt"
        or not path.is_relative_to(allowed)
        or not allowed.is_relative_to(base.resolve())
    ):
        raise ValueError("Unexpected archive reference")
    with path.open(encoding="utf-8-sig") as stream:
        title, url = (stream.readline().replace("\x00", "").strip() for _ in range(2))
    if (
        not title.startswith("Subject: ")
        or title[9:].strip() != str(subject).strip()
        or not url.startswith("URL: ")
        or not url[5:].strip()
    ):
        raise ValueError("Archive header does not match the tracker")
    return hashlib.sha256(url[5:].strip().encode()).hexdigest()


def read_trackers(root):
    rows, files = {}, {}
    blank = 0
    for folder in ("email-group-2025", "email-group"):
        for group in ("rosetta-group", "support-group"):
            name = f"{folder}/{group}-tracker.xlsx"
            files[name] = sha(root / name)
            book = load_workbook(root / name, data_only=True, keep_links=False)
            try:
                sheet = iter(book["人工标注"].rows)
                header = [cell.value for cell in next(sheet)]
                columns = [
                    header.index(h) for h in ("邮件主题", "是否为 License", "细类", "原邮件")
                ]
                for n, cells in enumerate(sheet, 2):
                    subject, flag, label, link = (cells[i] for i in columns)
                    if flag.value is None and label.value is None:
                        blank += 1
                        continue
                    positive = flag.value == "是"
                    code = (LICENSE if positive else TRACKER).get(label.value)
                    if flag.value not in ("是", "否") or not code:
                        raise ValueError(f"Invalid manual selection in {name} row {n}")
                    key = archive_id(root / folder, group, link, subject.value)
                    row = rows.setdefault(
                        key,
                        dict(
                            archive_id=key,
                            is_license=positive,
                            value=code,
                            sources=[],
                            holdout_row=None,
                        ),
                    )
                    if (row["is_license"], row["value"]) != (positive, code):
                        raise ValueError(f"Conflicting manual labels in {name} row {n}")
                    row["sources"].append({"file": name, "row": n})
            finally:
                book.close()
    return rows, files, blank


def cross_check(rows, file, *, platform_groups=None):
    holdout = platform_groups is not None
    # Older experiment scripts hashed the abbreviated archive key a second time.
    index = {hashlib.sha256(k[:20].encode()).hexdigest()[:16]: k for k in rows}
    if len(index) != len(rows):
        raise ValueError("Ambiguous historical conversation index")
    groups = {}
    with file.open(encoding="utf-8-sig", newline="") as stream:
        for n, item in enumerate(csv.DictReader(stream), 2):
            key = index.get(item["会话索引"])
            row = rows.get(key)
            source = {"file": item["标注表"], "row": int(item["行号"])}
            label = item["人工类别" if holdout else "人工细类"]
            if (
                not row
                or key in groups
                or not item["相似组"]
                or (holdout and item["相似组"] != platform_groups.get(key))
                or row["is_license"]
                or source not in row["sources"]
                or row["value"] != CSV.get(label)
            ):
                raise ValueError(f"Unmatched or inconsistent {file.name} row {n}")
            groups[key] = item["相似组"]
            if holdout:
                row["holdout_row"] = n
    if holdout:
        held = set(groups.values())
        if any(group in held and key not in groups for key, group in platform_groups.items()):
            raise ValueError("Platform holdout splits an original similarity group")
    elif groups.keys() != {key for key, row in rows.items() if not row["is_license"]}:
        raise ValueError("Incomplete platform cohort")
    return groups


def routing_matrices(file, summary):
    # Keep referrals to reviewers separate from the human fallback category.
    result = {key: {k: {} for k in CSV.values()} for key in ("first", "latest")}
    seen = set()
    updates = queued = 0
    with file.open(encoding="utf-8-sig", newline="") as stream:
        for item in csv.DictReader(stream):
            if not item["首封编号"] or item["首封编号"] in seen:
                raise ValueError("Invalid platform experiment case")
            seen.add(item["首封编号"])
            posts = int(item["客户来信数"])
            if posts < 1 or item["抽查后曾进复核"] not in ("0", "1"):
                raise ValueError("Invalid customer replay counts")
            updates += posts - 1
            queued += int(item["抽查后曾进复核"])
            for stage, prefix in (("first", "首封"), ("latest", "最终")):
                actual = CSV[item["真实类别"]]
                route = item[prefix + "分流"]
                if route not in ("自动归类", "暂标送审", "未分类送审"):
                    raise ValueError("Unknown review route")
                pred = CSV[item[prefix + "类别"]] if route == "自动归类" else "review"
                counts = result[stage][actual]
                counts[pred] = counts.get(pred, 0) + 1
    if (updates, queued) != (summary["updates"], summary["ever_queued"]):
        raise ValueError("Customer replay counts disagree with the report")
    return result


def prepare(root):
    rows, files, blank = read_trackers(root)
    poc = root / "poc-review"
    platform = "12.17-platform/predictions-group.csv"
    holdout = "12.17-platform-focus/tables/holdout-521.csv"
    groups = cross_check(rows, poc / platform)
    cross_check(rows, poc / holdout, platform_groups=groups)
    for path in (platform, holdout):
        files[path] = sha(poc / path)

    review = poc / "F94-submission/06-复验汇总.json"
    deployment = poc / "F94-deployment"
    evidence = poc / "12.17/license-lr-refine/evidence.json"
    routing = poc / "12.17-platform-coverage/最终方案/附件/首封与最终分流.csv"
    report = json.loads(review.read_text(encoding="utf-8-sig"))
    experiments = json.loads(evidence.read_text(encoding="utf-8-sig"))
    models = {k: sha(deployment / f"models/{k}.npz") for k in ("license", "platform")}
    manifest = sha(deployment / "SHA256SUMS")
    if models != report["delivery"]["models"] or manifest != report["delivery"]["sha256sums"]:
        raise ValueError("Model artifacts do not match the verified delivery")
    return {
        "rows": [rows[k] for k in sorted(rows)],
        "blank": blank,
        "files": files,
        "experiment": {
            "models": models,
            "manifest": manifest,
            "review": sha(review),
            "license_evidence": sha(evidence),
            "platform_evidence": sha(routing),
            "license": report["license"],
            "platform": report["platform"],
            "matrices": {
                k: experiments[k]["oof"]["joint"]["matrix"] for k in ("original", "grouped")
            },
            "routing": routing_matrices(routing, report["platform"]),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "evals/samples/demo/mail")
    parser.add_argument("--annotator", required=True)
    parser.add_argument("--apply", action="store_true", help="Commit the verified transaction")
    args = parser.parse_args()
    try:
        data = prepare(args.root)
    except (ValueError, KeyError, OSError, StopIteration) as exc:
        # Exceptions from workbook links may include a sensitive local path.
        detail = str(exc) if type(exc) is ValueError else type(exc).__name__
        parser.error(f"Historical source check failed ({detail})")
    command = [
        "docker",
        "compose",
        "--env-file",
        ".lab/env",
        "exec",
        "-T",
        "api",
        "email-digest",
        "import-annotations",
        "--annotator",
        args.annotator,
    ]
    if args.apply:
        command.append("--apply")
    result = subprocess.run(
        command, cwd=ROOT / "integrations/license-lab", input=json.dumps(data).encode(), check=False
    )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
