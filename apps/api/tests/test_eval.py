import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.eval_cases import save_eval_run
from app.learning.metrics import ScoredCase, score_cases
from app.models import EvalCase, EvalResult
from app.models.enums import UserRole
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation

FIXTURE = Path(__file__).resolve().parents[3] / "evals" / "fixtures" / "held_out.json"


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def test_synthetic_fixture_report_has_the_classification_scores() -> None:
    completed = subprocess.run(
        [sys.executable, str(FIXTURE.parents[1] / "run_eval.py"), str(FIXTURE)],
        cwd=FIXTURE.parents[2] / "apps" / "api",
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(completed.stdout)

    assert report["case_count"] == 3
    assert report["macro_f1"] == 0.5556
    assert report["recall"] == {"demo": 1.0, "quote_extend": 0.0, "quote_new": 1.0}
    assert report["confusion"]["quote_extend"]["quote_new"] == 1
    assert report["ad_false_kill_rate"] == 0.3333
    assert report["parsing_pass_rate"] == 1.0


def test_confirming_a_held_out_case_freezes_the_cleaned_input(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session, key="held-out", value="demo")
    decision = confirm(admin, annotation, "eval_case")

    case = db_session.scalar(select(EvalCase).where(EvalCase.confirmation_id == decision["id"]))
    assert case is not None
    assert case.category == "demo"
    assert "enterprise demonstration" in case.text
    scored = ScoredCase("demo", "inquiry", expected_marketing=False, predicted_marketing=False)
    run = save_eval_run(db_session, [(case, scored)], score_cases([scored]))
    stored = db_session.scalar(select(EvalResult).where(EvalResult.eval_run_id == run.id))
    assert stored is not None
    assert stored.correct is False
    assert run.macro_f1 == 0.0
