from importlib import import_module
from pathlib import Path
from urllib.parse import quote

import pytest


@pytest.fixture
def annotations(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    return import_module("evals.f94_annotations")


def test_opening_preview_stops_before_next_sender_and_reply(annotations):
    lines = [
        "Opening sender",
        "Jan 3, 2026, 1:00:00 PM",
        "\ue83a",
        "Preview of original request",
        "Later sender",
        "unread,",
        "Jan 3, 2026, 2:00:00 PM",
        "\ue83a",
        "\ue15f",
        "to support",
        "Later resolution",
    ]
    assert annotations._first_post(lines) == ("Preview of original request", "preview")


def test_transitive_duplicate_cluster_keeps_prior_exposure(annotations):
    original = "Could you extend our existing subscription for another year with current seats?"
    case = annotations.AnnotationCase
    cases = [
        case("a", "", "left", "Renew", original, "renew", True, True),
        case("b", "", "right", "Follow-up", original + "!", "renew", True, False),
        case("c", "", "right", "Re: Follow-up", "Different words.", "renew", True, False),
        case("d", "", "left", "Unrelated", "Independent request.", "trial", True, False),
    ]
    grouped = annotations._group_duplicates(list(reversed(cases)))
    assert [(c.cluster_id, c.prior_exposure) for c in grouped] == [
        ("a", True),
        ("a", True),
        ("a", True),
        ("d", False),
    ]


def test_tracker_join_rechecks_subject_and_respects_coarse_annotation(tmp_path: Path, annotations):
    xlsx = pytest.importorskip("openpyxl")
    flags = [("是", "未分类"), ("否", "Free Trial( New)")]
    for group, (flag, label) in zip(annotations.GROUPS, flags, strict=True):
        source = Path(group) / "2026-01" / "001_with spaces.txt"
        path = tmp_path / source
        path.parent.mkdir(parents=True)
        path.write_text(f"Subject: Feedback\nURL: https://example.test/{group}\n", encoding="utf-8")
        book = xlsx.Workbook()
        sheet = book.active
        sheet.title = "人工标注"
        sheet.append(["组别", "邮件主题", "是否为 License", "细类", "原邮件"])
        sheet.append([group, "Feedback", flag, label, "2026-01/001"])
        sheet["E2"].hyperlink = quote(source.as_posix())
        book.save(tmp_path / f"{group}-tracker.xlsx")
    cases, audit = annotations.load_annotations(tmp_path)
    assert {(c.category, c.is_license) for c in cases} == {
        ("unclassified", True),
        ("unclassified", False),
    }
    assert audit["matched_sources"] == 2
    assert audit["body_inputs"] == {"subject_only": 2}
    path.write_text("Subject: Wrong thread\nURL: https://example.test/x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="source header mismatch"):
        annotations.load_annotations(tmp_path)
