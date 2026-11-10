import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.pipeline.cleaning import load_cleaning_rules

RUNNER_PATH = Path(__file__).resolve().parents[3] / "evals" / "parsing" / "run_parsing.py"


def load_runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_parsing", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = load_runner()
RULES = load_cleaning_rules()
CASES, ORPHANS = runner.find_cases()


@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
def test_case(case: object) -> None:
    problems = runner.check(case, RULES)
    assert not problems, "\n".join(problems)


def test_case_files_pair_up() -> None:
    assert ORPHANS == []
    assert len(CASES) >= 10


EMAIL = b"""From: a@example.com
Subject: Test
Date: Tue, 03 Nov 2026 10:00:00 +0000
Content-Type: text/plain; charset=utf-8

Please quote 5 seats.

Regards,
Ann
"""
EXPECTED = {
    "note": "test case",
    "text": "Please quote 5 seats.",
    "signature": "Ann",
    "attachments": [],
}


@pytest.fixture
def cases(tmp_path: Path) -> Path:
    (tmp_path / "one.eml").write_bytes(EMAIL)
    write_expected(tmp_path, "one", EXPECTED)
    return tmp_path


def write_expected(root: Path, name: str, data: object) -> None:
    (root / f"{name}.expected.json").write_text(json.dumps(data), encoding="utf-8")


def problems(root: Path, name: str = "one") -> list[str]:
    found, orphans = runner.find_cases(root)
    return orphans + [p for case in found if case.name == name for p in runner.check(case, RULES)]


def test_passing_case(cases: Path) -> None:
    assert problems(cases) == []
    assert runner.main([], root=cases) == 0


def test_differences_are_shown_as_a_diff(cases: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_expected(
        cases, "one", EXPECTED | {"text": "Please quote 6 seats.", "attachments": ["a.pdf"]}
    )

    assert runner.main([], root=cases) == 1
    err = capsys.readouterr().err
    assert "one: text differs:" in err
    assert "one:   -Please quote 6 seats." in err
    assert "one:   +Please quote 5 seats." in err
    assert "one: attachments: expected ['a.pdf'], got []" in err


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "must hold an object"),
        (EXPECTED | {"extra": 1}, "unknown keys ['extra']"),
        ({k: v for k, v in EXPECTED.items() if k != "signature"}, "missing keys ['signature']"),
        (EXPECTED | {"note": " "}, "note must say what the case covers"),
        (EXPECTED | {"text": None}, "text must be a string"),
        (EXPECTED | {"signature": 1}, "signature must be a string or null"),
        (EXPECTED | {"attachments": "a.pdf"}, "attachments must be an array of strings"),
    ],
)
def test_invalid_expected_files(cases: Path, data: object, message: str) -> None:
    write_expected(cases, "one", data)
    assert len(found := problems(cases)) == 1
    assert message in found[0]


def test_missing_and_orphan_files(cases: Path) -> None:
    (cases / "one.expected.json").rename(cases / "two.expected.json")
    assert problems(cases) == [
        "two: two.expected.json has no two.eml",
        "one: missing one.expected.json",
    ]
    (cases / "broken.eml").write_bytes(b"")
    write_expected(cases, "broken", EXPECTED)
    assert "broken: cannot parse broken.eml (empty message)" in problems(cases, "broken")


def test_update_keeps_the_note(cases: Path) -> None:
    write_expected(cases, "one", EXPECTED | {"text": "old"})
    (cases / "new.eml").write_bytes(EMAIL)

    assert runner.main(["--update"], root=cases) == 1
    assert json.loads((cases / "one.expected.json").read_text(encoding="utf-8")) == EXPECTED
    created = json.loads((cases / "new.expected.json").read_text(encoding="utf-8"))
    assert created == EXPECTED | {"note": ""}

    found = {case.name: case for case in runner.find_cases(cases)[0]}
    assert runner.update(found["one"], RULES) is False


def test_selected_cases_and_rules(
    cases: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copy(cases / "one.eml", cases / "other.eml")
    write_expected(cases, "other", EXPECTED | {"text": "wrong"})

    assert runner.main(["one"], root=cases) == 0
    assert "1 parsing case(s) OK" in capsys.readouterr().out
    assert runner.main(["one", "nope"], root=cases) == 1
    assert "nope: no such case" in capsys.readouterr().err

    bad_rules = tmp_path_factory.mktemp("rules") / "rules.toml"
    bad_rules.write_text("max_chars = 1", encoding="utf-8")
    assert runner.main(["--rules", str(bad_rules), "one"], root=cases) == 1
    assert "missing key" in capsys.readouterr().err


def test_empty_case_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert runner.main([], root=tmp_path) == 1
    assert "no parsing cases" in capsys.readouterr().err
