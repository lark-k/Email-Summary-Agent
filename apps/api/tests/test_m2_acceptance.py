"""M2 acceptance. Synthetic scores check the gate, not business accuracy.

A candidate whose category description was deliberately broken is blocked when the fixed
evaluation fixture regresses. Both runs use one example set. After a passing activation,
reprocessing bypasses the classification cache, keeps a locked field, and shows the diff.
Rolling all the way back restores the previous configuration hash.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.configs import begin_settings_change, finish_settings_change
from app.models import Category, EvalRun
from app.models.enums import UserRole
from app.pipeline.classify import ClassificationPolicy, classify_threads
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import VALID, Recorder, classification, prepare, quote
from tests.test_improvement_center import Runner, error_code, job, ok

BROKEN = "WRONG: ignore the customer's request and classify every message as a demo."
WINDOW = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


@pytest.fixture
def runner(app: FastAPI, db_session: Session) -> Runner:
    runner = Runner(db_session)
    app.state.job_runner = runner
    return runner


@pytest.fixture
def admin(api: TestClient, db_session: Session, runner: Runner) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def test_a_broken_category_description_fails_the_gate_on_one_example_set(
    admin: TestClient, db_session: Session, app: FastAPI
) -> None:
    confirm(
        admin, new_annotation(admin, db_session, key="example-set", value="quote_new"), "example"
    )
    original = ok(admin.get("/api/configs"))["active"]
    quote_new = db_session.scalar(select(Category).where(Category.code == "quote_new"))
    assert quote_new is not None
    quote_new.description_en = BROKEN
    db_session.flush()
    settings = app.state.settings
    begin_settings_change(db_session, settings)
    finish_settings_change(db_session, settings, None)
    db_session.flush()

    candidate = ok(admin.get("/api/configs"))["candidate"]
    description = next(
        item["description"]
        for item in candidate["snapshot"]["pipeline"]["categories"]
        if item["code"] == "quote_new"
    )
    assert description == BROKEN
    version_id = candidate["example_set_version_id"]
    assert version_id is not None
    baseline, proposed = _fixture(db_session, original["id"], candidate["id"], version_id)

    compared = ok(admin.get("/api/evaluations/comparison"))
    assert compared["example_set_version_id"] == version_id
    assert compared["baseline"]["example_set_version_id"] == version_id
    assert compared["proposed"]["example_set_version_id"] == version_id
    assert compared["gate"]["status"] == "fail"
    assert "ad_false_kill_rose" in compared["gate"]["reasons"]

    refused = admin.post(
        "/api/configs/activate",
        json={
            "baseline_run_id": baseline.id,
            "candidate_run_id": proposed.id,
            "signature": "The description was broken on purpose.",
        },
    )
    assert error_code(refused, 409) == "fail"
    assert ok(admin.get("/api/configs"))["active"]["content_hash"] == original["content_hash"]


def test_reprocess_respects_locks_and_rollback_restores_the_hash(
    admin: TestClient, db_session: Session
) -> None:
    original = ok(admin.get("/api/configs"))["active"]
    (thread_id,) = prepare(db_session, quote())
    client = Recorder({**VALID, "category": "demo", "summary_en": "Cached summary."})
    classify_threads(db_session, [thread_id], client=client, policy=ClassificationPolicy())
    classify_threads(db_session, [thread_id], client=client, policy=ClassificationPolicy())
    assert len(client.requests) == 1
    row = classification(db_session, thread_id)
    row.locked_fields = ["category"]
    db_session.flush()
    kept_category = row.category_id

    started = ok(admin.post("/api/reprocess", json=WINDOW), 202)
    finished = job(admin, started["id"])
    assert finished["status"] == "succeeded"
    assert finished["processed_count"] == 1
    proposal = ok(admin.get("/api/reprocess/proposals"))["items"][0]
    changes = {item["field"]: item for item in proposal["diff"]}
    assert changes["category"]["locked"] is True
    assert changes["category"]["after"] == "quote_new"
    assert changes["summary_en"]["locked"] is False
    assert changes["summary_en"]["before"] == "Cached summary."

    ok(admin.post(f"/api/reprocess/proposals/{proposal['id']}/apply"))
    db_session.expire_all()
    updated = classification(db_session, thread_id)
    assert updated.category_id == kept_category
    assert updated.summary_en == "quote_new: Quote request"

    confirm(admin, new_annotation(admin, db_session, key="rollback-set", value="demo"), "example")
    candidate = ok(admin.get("/api/configs"))["candidate"]
    version_id = candidate["example_set_version_id"]
    baseline, proposed = _fixture(
        db_session, original["id"], candidate["id"], version_id, kill=0.0, candidate_f1=0.9
    )
    signed = ok(
        admin.post(
            "/api/configs/activate",
            json={
                "baseline_run_id": baseline.id,
                "candidate_run_id": proposed.id,
                "signature": "Same scores; the sample is still small.",
            },
        )
    )
    assert signed["active"]["content_hash"] == candidate["content_hash"]
    restored = ok(admin.post("/api/configs/rollback", json={"effective_config_id": original["id"]}))
    assert restored["active"]["content_hash"] == original["content_hash"]


def _fixture(
    session: Session,
    active_id: int,
    candidate_id: int,
    version_id: int,
    *,
    kill: float = 0.25,
    candidate_f1: float = 0.4,
) -> tuple[EvalRun, EvalRun]:
    """Fixed scores standing in for a broken prompt. Not a measure of accuracy."""
    shared = {
        "example_set_version_id": version_id,
        "parsing_pass_rate": 1.0,
        "recall": {"quote_new": 0.9},
        "confusion": {},
        "case_count": 1,
    }
    baseline = EvalRun(
        effective_config_id=active_id, macro_f1=0.9, ad_false_kill_rate=0.0, **shared
    )
    proposed = EvalRun(
        effective_config_id=candidate_id,
        macro_f1=candidate_f1,
        ad_false_kill_rate=kill,
        **shared,
    )
    session.add_all([baseline, proposed])
    session.flush()
    return baseline, proposed
