import importlib.util
import json
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import UNCLASSIFIED_CODE, Category

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples"


def load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_synthetic", SAMPLES_DIR / "check_synthetic.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = load_checker()


@pytest.fixture
def sample_copy(tmp_path: Path) -> Path:
    root = tmp_path / "synthetic"
    shutil.copytree(SAMPLES_DIR / "synthetic", root)
    return root


def edit_manifest(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = root / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def entry(manifest: dict[str, Any], file: str) -> dict[str, Any]:
    return next(e for e in manifest["messages"] if e["file"] == file)


def test_synthetic_samples_pass() -> None:
    assert checker.check() == []


def test_main_reports_success(capsys: pytest.CaptureFixture[str]) -> None:
    assert checker.main(["check_synthetic.py"]) == 0
    assert "OK" in capsys.readouterr().out


class TestDetectsProblems:
    def errors(self, root: Path, fragment: str) -> list[str]:
        errors = checker.check(root)
        assert any(fragment in e for e in errors), errors
        return errors

    def test_file_not_in_manifest(self, sample_copy: Path) -> None:
        shutil.copy(sample_copy / "customer" / "demo_1.eml", sample_copy / "customer" / "x.eml")
        self.errors(sample_copy, "customer/x.eml: file is not listed")

    def test_listed_file_missing(self, sample_copy: Path) -> None:
        (sample_copy / "customer" / "demo_1.eml").unlink()
        self.errors(sample_copy, "customer/demo_1.eml: listed in the manifest but missing")

    def test_mbox_index_mismatch(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy,
            lambda m: m["messages"].remove(next(e for e in m["messages"] if e.get("index") == 1)),
        )
        self.errors(sample_copy, "threads/demo_2.mbox: manifest indexes")

    def test_not_marked_synthetic(self, sample_copy: Path) -> None:
        edit_manifest(sample_copy, lambda m: m.update(synthetic=False))
        self.errors(sample_copy, '"synthetic": true')

    def test_sample_without_synthetic_header(self, sample_copy: Path) -> None:
        path = sample_copy / "customer" / "demo_1.eml"
        path.write_bytes(re.sub(rb"X-Synthetic-Sample: true\r?\n", b"", path.read_bytes()))
        self.errors(sample_copy, "missing X-Synthetic-Sample")

    def test_message_id_mismatch(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy, lambda m: entry(m, "customer/demo_1.eml").update(message_id="<x@y>")
        )
        self.errors(sample_copy, "customer/demo_1.eml: Message-ID")

    def test_subject_mismatch(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy,
            lambda m: entry(m, "customer/inquiry_2.eml").update(subject="咨询"),
        )
        self.errors(sample_copy, "decoded subject")

    def test_business_date_mismatch(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy,
            lambda m: entry(m, "customer/demo_1.eml").update(business_date="2026-11-06"),
        )
        self.errors(sample_copy, "business date 2026-11-05")

    def test_wrong_group(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy,
            lambda m: entry(m, "customer/unknown_group_1.eml").update(
                groups=["sales@example.com"], group_match="list_id"
            ),
        )
        self.errors(sample_copy, "headers imply [] via None")

    def test_unsupported_filter_rule(self, sample_copy: Path) -> None:
        edit_manifest(
            sample_copy,
            lambda m: entry(m, "customer/demo_1.eml").update(
                filter="marketing", filter_rule="blocked_domain"
            ),
        )
        self.errors(sample_copy, "do not support filter rule 'blocked_domain'")

    def test_unknown_category(self, sample_copy: Path) -> None:
        edit_manifest(sample_copy, lambda m: m["threads"]["demo_1"].update(category="sales"))
        self.errors(sample_copy, "unknown category 'sales'")

    def test_too_few_samples_for_category(self, sample_copy: Path) -> None:
        edit_manifest(sample_copy, lambda m: m["threads"]["demo_1"].update(category="inquiry"))
        self.errors(sample_copy, "category 'demo': 1 threads")

    def test_reply_in_wrong_thread(self, sample_copy: Path) -> None:
        def move(m: dict[str, Any]) -> None:
            entry(m, "threads/invoice_extend_2c.eml")["thread"] = "invoice_extend_1"

        edit_manifest(sample_copy, move)
        self.errors(sample_copy, "but is in a different thread")

    def test_missing_feature_coverage(self, sample_copy: Path) -> None:
        def drop(m: dict[str, Any]) -> None:
            for e in m["messages"]:
                e["features"] = [f for f in e["features"] if f != "business_day_boundary"]

        edit_manifest(sample_copy, drop)
        self.errors(sample_copy, "no sample covers feature 'business_day_boundary'")


def test_category_codes_match_seed(db_session: Session) -> None:
    seeded = list(db_session.scalars(select(Category.code).order_by(Category.sort_order)))
    assert list(checker.CATEGORY_CODES) == seeded
    assert checker.UNCLASSIFIED == UNCLASSIFIED_CODE
