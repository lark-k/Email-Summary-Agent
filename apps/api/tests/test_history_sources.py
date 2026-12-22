"""Small, invented inputs for the local-only reader and aggregate evidence checks."""

import json
from importlib import import_module
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.learning.grouping_v1 import digest
from app.learning.history_baselines import (
    AUTOMATIC,
    LICENSE,
    Experiment,
    verify_baselines,
)
from app.models.enums import CategoryCode


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    return import_module("evals.import_history")


def trackers(root, *, issue=""):
    for folder in ("email-group-2025", "email-group"):
        for group in ("support-group", "rosetta-group"):
            book = Workbook()
            sheet = book.active
            sheet.title = "人工标注"
            sheet.append(["邮件主题", "是否为 License", "细类", "原邮件"])
            path = root / folder / group
            path.mkdir(parents=True)
            tag = "是" if group == "rosetta-group" else "否"
            if issue == "conflict" and folder == "email-group":
                tag = "是"
            sheet.append(["Sensitive subject", tag, "未分类", "text"])
            if issue == "partial":
                sheet["C2"].value = None
            sheet["D2"].hyperlink = f"{group}/test%20mail.txt"
            if issue == "traversal":
                sheet["D2"].hyperlink = "../hidden.txt"
            sheet.append(["Not labeled", None, None, "text"])
            (path / "test mail.txt").write_text(
                f"Subject: Sensitive subject\nURL: https://private.example/{group}\nPrivate mail",
                encoding="utf-8",
            )
            book.save(path.parent / f"{group}-tracker.xlsx")
            book.close()


def test_reader_keeps_both_sources_and_only_manual_categories(reader, tmp_path):
    trackers(tmp_path)
    rows, files, blank = reader.read_trackers(tmp_path)
    assert len(files) == 4 and blank == 4 and len(rows) == 2
    key = digest("https://private.example/support-group")
    assert not rows[key]["is_license"] and rows[key]["value"] == "unclassified"
    assert len(rows[key]["sources"]) == 2
    assert rows[digest("https://private.example/rosetta-group")]["is_license"]
    doc = json.dumps(rows)
    assert all(token not in doc for token in ("Sensitive", "private.example", ".txt", "Private"))
    file = tmp_path / "labels.csv"
    header = "会话索引,标注表,行号,相似组,人工细类,人工类别,主方案\n"
    row = f"{digest(key[:20])[:16]},email-group/support-group-tracker.xlsx,2,a,未分类,未分类,激活\n"
    file.write_text(header + row, encoding="utf-8-sig")
    groups = reader.cross_check(rows, file)
    reader.cross_check(rows, file, platform_groups=groups)
    assert rows[key]["holdout_row"] == 2 and rows[key]["value"] == "unclassified"
    with pytest.raises(ValueError, match="splits"):
        reader.cross_check(rows, file, platform_groups=groups | {"missing": "a"})
    for bad in (row + row, row.replace(",2,", ",3,"), row.replace("未分类", "激活"), ""):
        file.write_text(header + bad, encoding="utf-8-sig")
        with pytest.raises(ValueError):
            reader.cross_check(rows, file)


@pytest.mark.parametrize("issue", ["conflict", "partial", "traversal"])
def test_invalid_manual_sources_fail(reader, tmp_path, issue):
    trackers(tmp_path, issue=issue)
    with pytest.raises(ValueError):
        reader.read_trackers(tmp_path)


def test_routing_is_separate_from_manual_categories(reader, tmp_path):
    file = tmp_path / "review.csv"
    file.write_text(
        "首封编号,真实类别,首封分流,首封类别,最终分流,最终类别,客户来信数,抽查后曾进复核\n"
        "A,产品演示,暂标送审,一般咨询,自动归类,产品演示,3,1\n"
        "B,未分类,未分类送审,未分类,自动归类,产品演示,1,0\n",
        encoding="utf-8",
    )
    result = reader.routing_matrices(file, {"updates": 2, "ever_queued": 1})
    with pytest.raises(ValueError, match="disagree"):
        reader.routing_matrices(file, {"updates": 3, "ever_queued": 1})
    assert result["first"]["demo"] == {"review": 1}
    assert result["first"]["unclassified"] == {"review": 1}
    assert result["latest"]["unclassified"] == {"demo": 1}


def test_experiments_require_all_metrics_to_match_the_evidence():
    sha = digest("parameter")
    model = {"license": sha, "platform": digest("other")}
    matrix = [[int(i == j) for i in range(5)] for j in range(5)]
    routing = {k.value: {} for k in CategoryCode}
    routing["demo"] = {"demo": 1, "review": 1}
    routing["unclassified"] = {"review": 2464}

    def perfect(n):
        return dict(
            support=n, predicted=n, correct=n, f1=float(n), precision=float(n), recall=float(n)
        )

    automatic = {code: perfect(int(code == "demo")) for code in AUTOMATIC}
    stage = dict(
        automatic=1,
        business_automatic=1,
        business_coverage=0.5,
        correct=1,
        automatic_per_class=automatic,
        full_per_class=automatic
        | {"demo": perfect(1) | {"support": 2, "recall": 0.5, "f1": 2 / 3}},
    )
    experiment = Experiment(
        models=model,
        manifest=sha,
        review=sha,
        license_evidence=sha,
        platform_evidence=sha,
        matrices={"original": matrix, "grouped": matrix},
        routing={"first": routing, "latest": routing},
        license=dict(
            count=5,
            license=4,
            correct_dispatch=4,
            missed=0,
            wrong_class=0,
            false_dispatch=0,
            macro_f1=1.0,
            decision_sha256=sha,
            per_class={k: perfect(1) for k in LICENSE[:-1]},
        ),
        platform=dict(
            count=2466,
            business=2,
            updates=1530,
            ever_queued=507,
            decision_sha256=sha,
            first=stage,
            latest=stage,
        ),
    )
    counts = {code: 1 for code in LICENSE}, {"demo": 2, "unclassified": 2837}
    result = verify_baselines(experiment, *counts)
    assert result["license"]["method"] == "stratified"
    assert result["platform"]["excluded_without_confirmed_customer_first"] == 373
    assert result["platform"]["model_sha256"] == model["platform"]
    assert result["platform"]["metrics"]["latest"]["full_per_class"]["demo"]["f1"] == 2 / 3
    experiment.license["macro_f1"] = 0.9
    with pytest.raises(ValueError, match="disagree"):
        verify_baselines(experiment, *counts)
