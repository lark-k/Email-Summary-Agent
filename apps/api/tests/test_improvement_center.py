from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.learning.batch import fail_abandoned_jobs
from app.models import ConfigAudit, EvalResult, FilterEntry, Message, MessageGroup, Suggestion
from app.models.enums import GroupMatch, UserRole
from app.pipeline.classify import ClassificationPolicy
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import VALID, Recorder, classification, classify_local, prepare, quote
from tests.test_suggestions import accept, batch, listed, mine, state
from tests.test_threads import at, msg

QUOTE_BODY = "Please send a quote for a new site license, with pricing for twenty seats."


class Runner:
    """Runs submitted jobs on the test connection, at once or when told to."""

    def __init__(self, session: Session, *, defer: bool = False) -> None:
        self.session = session
        self.defer = defer
        self.waiting: list[Callable[[Session], None]] = []

    def submit(self, name: str, work: Callable[[Session], None]) -> None:
        self.waiting.append(work)
        if not self.defer:
            self.run()

    def run(self) -> None:
        while self.waiting:
            work = self.waiting.pop(0)
            with Session(
                bind=self.session.connection(),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ) as session:
                work(session)


@pytest.fixture
def runner(app: FastAPI, db_session: Session) -> Runner:
    runner = Runner(db_session)
    app.state.job_runner = runner
    return runner


@pytest.fixture
def admin(api: TestClient, db_session: Session, runner: Runner) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


@pytest.fixture
def held_out(admin: TestClient, db_session: Session) -> TestClient:
    confirm(admin, new_annotation(admin, db_session, key="held-1"), "eval")
    confirm(admin, new_annotation(admin, db_session, key="held-2", body=QUOTE_BODY), "eval")
    return admin


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def error_code(response: Any, status: int) -> str:
    assert response.status_code == status, response.text
    return response.json()["error"]["details"][0]["code"]


def make_candidate(api: TestClient, domain: str = "customer.example") -> dict:
    ok(api.patch("/api/settings/general", json={"company_domains": [domain]}))
    candidate = state(api)["candidate"]
    assert candidate is not None
    return candidate


def evaluate(api: TestClient, target: str) -> dict:
    return ok(api.post("/api/evaluations", json={"target": target}), 202)


def job(api: TestClient, job_id: int) -> dict:
    return ok(api.get(f"/api/batch-jobs/{job_id}"))


def test_summary_budget_tracks_pinned_provider_not_environment(
    held_out: TestClient, app: FastAPI, runner: Runner
) -> None:
    admin = held_out
    active = state(admin)["active"]
    settings = app.state.settings
    settings.llm_provider = "openai"
    settings.llm_daily_token_limit = 1
    settings.batch_size = 1
    candidate = make_candidate(admin)
    preview = "/api/evaluations/estimate"
    offline = dict(target="active", effective_config_id=active["id"], multiple_batches=True)
    plan = ok(admin.get(preview, params=offline))
    assert plan["allowed"] and not plan["uses_token_budget"]
    window = {"date_from": "2026-11-01", "date_to": "2026-11-30"}
    assert not ok(admin.get("/api/reprocess/estimate", params=window))["uses_token_budget"]
    settings.llm_provider = "fake"
    paid = dict(target="candidate", effective_config_id=candidate["id"], multiple_batches=True)
    plan = ok(admin.get(preview, params=paid))
    assert plan["uses_token_budget"] and plan["reason"] == "budget"
    rejected = ok(admin.post("/api/evaluations", json=paid), 202)
    assert (rejected["status"], rejected["reason"]) == ("rejected", "budget")
    assert not runner.waiting


def test_server_blocks_a_simulated_candidate_or_rollback(
    held_out: TestClient, app: FastAPI
) -> None:
    admin = held_out
    candidate = make_candidate(admin)
    settings = app.state.settings
    settings.llm_require_real = True
    query = {"target": "candidate", "multiple_batches": True}
    assert (
        error_code(admin.get("/api/evaluations/estimate", params=query), 409)
        == "real_summary_required"
    )
    assert error_code(admin.post("/api/evaluations", json=query), 409) == "real_summary_required"
    rejected = admin.post("/api/configs/rollback", json={"effective_config_id": candidate["id"]})
    assert error_code(rejected, 409) == "real_summary_required"
    assert state(admin)["candidate"]["id"] == candidate["id"]


def test_evaluate_compare_activate_and_roll_back(held_out: TestClient) -> None:
    admin = held_out
    original = state(admin)["active"]
    estimate = ok(admin.get("/api/evaluations/estimate", params={"target": "active"}))
    assert (estimate["conversations"], estimate["allowed"]) == (2, True)
    assert estimate["tokens"] > 0
    missing = admin.get("/api/evaluations/estimate", params={"target": "candidate"})
    assert error_code(missing, 409) == "candidate_missing"
    assert error_code(admin.post("/api/evaluations", json={"target": "candidate"}), 409) == (
        "candidate_missing"
    )

    candidate = make_candidate(admin)
    proposed = evaluate(admin, "candidate")
    assert proposed["status"] == "running"
    assert len(proposed["params"]["case_ids"]) == 2
    finished = job(admin, proposed["id"])
    assert finished["status"] == "succeeded" and finished["processed_count"] == 2
    assert finished["effective_config_id"] == candidate["id"]
    baseline = job(admin, evaluate(admin, "active")["id"])
    assert baseline["effective_config_id"] == original["id"]
    assert "example_set_version_id" not in baseline.keys() | candidate.keys()

    result = ok(admin.get("/api/evaluations/comparison"))
    assert result["candidate"]["id"] == candidate["id"]
    assert result["baseline"]["id"] == baseline["eval_run_id"]
    assert result["proposed"]["id"] == finished["eval_run_id"]
    assert result["gate"]["status"] == "needs_signature"
    assert result["gate"]["comparable"] and not result["gate"]["sufficient"]
    assert sum(result["case_counts"].values()) == 2
    assert result["min_cases_per_category"] == 20
    runs = ok(admin.get("/api/evaluations"))
    assert [r["id"] for r in runs["items"]] == [baseline["eval_run_id"], finished["eval_run_id"]]
    assert ok(admin.get("/api/batch-jobs", params={"kind": "eval"}))["total"] == 2

    activation = {
        "baseline_run_id": baseline["eval_run_id"],
        "candidate_run_id": finished["eval_run_id"],
    }
    refused = admin.post("/api/configs/activate", json=activation)
    assert error_code(refused, 409) == "needs_signature"
    signed = {**activation, "signature": "Two cases only; reviewed by hand."}
    assert ok(admin.post("/api/configs/activate", json=signed))["active"]["id"] == candidate["id"]

    history = ok(admin.get("/api/configs/history"))
    assert [e["action"] for e in history["entries"]][:2] == ["activate", "gate"]
    assert [c["id"] for c in history["previous"]] == [original["id"]]
    restored = admin.post("/api/configs/rollback", json={"effective_config_id": original["id"]})
    assert ok(restored)["active"]["id"] == original["id"]
    history = ok(admin.get("/api/configs/history"))
    assert history["entries"][0]["action"] == "rollback"
    assert [c["id"] for c in history["previous"]] == [candidate["id"]]

    trend = ok(admin.get("/api/metrics/trend", params={"weeks": 3}))
    assert len(trend["weeks"]) == 3
    starts = [w["week_start"] for w in trend["weeks"]]
    assert starts == sorted(starts)
    assert {e["id"] for e in trend["evaluations"]} == set(activation.values())
    assert [e["active"] for e in trend["evaluations"]] == [False, True]


@pytest.mark.parametrize("legacy", ["active", "candidate"])
def test_single_line_evaluations_remain_visible_but_cannot_authorize_activation(
    held_out: TestClient, db_session: Session, legacy: str
) -> None:
    admin = held_out
    original = state(admin)["active"]
    make_candidate(admin)
    runs = {
        target: job(admin, evaluate(admin, target)["id"])["eval_run_id"]
        for target in ("active", "candidate")
    }
    # Simulate a stored score from before both workflow outputs were recorded.
    old = db_session.scalars(
        select(EvalResult).where(EvalResult.eval_run_id == runs[legacy])
    ).first()
    assert old is not None
    old.predictions = None
    db_session.flush()
    comparison = ok(admin.get("/api/evaluations/comparison"))
    assert comparison["baseline"]["id"] == runs["active"]
    assert comparison["proposed"]["id"] == runs["candidate"]
    assert comparison["gate"]["reasons"] == ["workflow_predictions_missing"]
    refused = admin.post(
        "/api/configs/activate",
        json={
            "baseline_run_id": runs["active"],
            "candidate_run_id": runs["candidate"],
            "signature": "Reviewed the stored scores",
        },
    )
    assert error_code(refused, 409) == "not_comparable"
    assert state(admin)["active"]["id"] == original["id"]

    job(admin, evaluate(admin, legacy)["id"])
    assert ok(admin.get("/api/evaluations/comparison"))["gate"]["comparable"]


def test_cancel_stops_a_waiting_job_and_abandoned_jobs_fail(
    held_out: TestClient, runner: Runner, db_session: Session
) -> None:
    runner.defer = True
    started = evaluate(held_out, "active")
    cancelled = ok(held_out.post(f"/api/batch-jobs/{started['id']}/cancel"))
    assert cancelled["cancel_requested"] is True
    runner.run()
    assert job(held_out, started["id"])["status"] == "cancelled"
    again = held_out.post(f"/api/batch-jobs/{started['id']}/cancel")
    assert error_code(again, 409) == "batch_not_running"
    assert held_out.get("/api/batch-jobs/999999999").status_code == 404

    left = evaluate(held_out, "active")
    assert fail_abandoned_jobs(db_session) == 1
    assert job(held_out, left["id"])["status"] == "failed"
    runner.waiting.clear()


def test_reprocess_proposals_are_applied_or_discarded(
    admin: TestClient, db_session: Session
) -> None:
    first, second = prepare(
        db_session, quote(), msg("<q2@x>", at(3, 10), body_text="Quote for 30 seats please.")
    )
    classify_local(
        db_session, [first, second], client=Recorder(VALID, VALID), policy=ClassificationPolicy()
    )
    classification(db_session, first).locked_fields = ["summary_en"]
    db_session.flush()
    window = {"date_from": "2026-11-01", "date_to": "2026-11-30"}
    estimate = ok(admin.get("/api/reprocess/estimate", params=window))
    assert estimate["conversations"] == 2
    backwards = admin.post(
        "/api/reprocess", json={"date_from": "2026-11-30", "date_to": "2026-11-01"}
    )
    assert error_code(backwards, 422) == "before_date_from"

    started = ok(admin.post("/api/reprocess", json=window), 202)
    assert job(admin, started["id"])["status"] == "succeeded"
    assert started["params"]["thread_ids"] == sorted([first, second])
    proposals = ok(admin.get("/api/reprocess/proposals"))
    assert proposals["total"] == 2
    by_thread = {p["thread_id"]: p for p in proposals["items"]}
    locked = {c["field"]: c["locked"] for c in by_thread[first]["diff"]}
    assert locked["summary_en"] is True
    assert by_thread[first]["thread_subject"]

    kept = classification(db_session, first).summary_en
    applied = ok(admin.post(f"/api/reprocess/proposals/{by_thread[first]['id']}/apply"))
    assert applied["status"] == "applied"
    db_session.expire_all()
    assert classification(db_session, first).summary_en == kept
    repeat = admin.post(f"/api/reprocess/proposals/{by_thread[first]['id']}/discard")
    assert error_code(repeat, 409) == "reprocess_not_pending"
    discarded = ok(admin.post(f"/api/reprocess/proposals/{by_thread[second]['id']}/discard"))
    assert discarded["status"] == "discarded"
    assert classification(db_session, second).summary_en == VALID["summary_en"]
    assert ok(admin.get("/api/reprocess/proposals"))["total"] == 0
    assert ok(admin.get("/api/reprocess/proposals", params={"status": "applied"}))["total"] == 1


def test_library_endpoints_are_removed(admin: TestClient) -> None:
    assert admin.get("/api/examples").status_code == 404
    assert admin.get("/api/example-sets/1").status_code == 404
    for action in ("enable", "disable"):
        assert admin.post(f"/api/examples/1/{action}").status_code == 404


def test_revoking_removes_only_the_entry_the_acceptance_created(
    admin: TestClient, db_session: Session
) -> None:
    batch(admin, db_session, field="is_marketing", value=True, old=False)
    mine(admin)
    (row,) = listed(admin, "domain_filter")
    pending = admin.post(f"/api/suggestions/{row['id']}/revoke")
    assert error_code(pending, 409) == "suggestion_not_accepted"
    accepted = accept(admin, row)
    assert accepted["filter_entry_id"] is not None
    assert state(admin)["candidate"]["snapshot"]["filters"]["blocked_domains"] == [
        "customer.example"
    ]

    revoked = ok(admin.post(f"/api/suggestions/{row['id']}/revoke", json={"note": "Too broad"}))
    assert revoked["status"] == "revoked" and revoked["revocation_note"] == "Too broad"
    assert revoked["revoked_by_id"] is not None and revoked["revoked_at"]
    assert db_session.get(FilterEntry, accepted["filter_entry_id"]) is None
    candidate = state(admin)["candidate"]
    assert candidate is None or candidate["snapshot"]["filters"]["blocked_domains"] == []
    assert ok(admin.post(f"/api/suggestions/{row['id']}/revoke"))["status"] == "revoked"
    again = admin.post(f"/api/suggestions/{row['id']}/accept", json={})
    assert error_code(again, 409) == "suggestion_already_decided"
    assert listed(admin, status="revoked")[0]["id"] == row["id"]
    mine(admin)
    assert [r["id"] for r in listed(admin, "domain_filter")] == [row["id"]]
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            update(Suggestion).where(Suggestion.id == row["id"]).values(status="accepted")
        )


def test_revoking_keeps_a_filter_that_existed_before(
    admin: TestClient, db_session: Session
) -> None:
    batch(admin, db_session, field="is_marketing", value=True, old=False)
    mine(admin)
    (row,) = listed(admin, "domain_filter")
    ok(
        admin.post(
            "/api/settings/filters",
            json={"action": "block", "target": "domain", "value": "customer.example"},
        ),
        201,
    )
    assert accept(admin, row)["filter_entry_id"] is None
    ok(admin.post(f"/api/suggestions/{row['id']}/revoke"))
    entries = db_session.scalars(select(FilterEntry.value)).all()
    assert "customer.example" in entries


def test_discard_clears_the_candidate_and_is_audited(
    admin: TestClient, db_session: Session
) -> None:
    original = state(admin)["active"]
    candidate = make_candidate(admin)
    result = ok(admin.post("/api/configs/discard"))
    assert (result["active"]["id"], result["unresolved"]) == (original["id"], [])
    assert state(admin)["candidate"] is None
    audit = db_session.scalar(select(ConfigAudit).order_by(ConfigAudit.id.desc()).limit(1))
    assert audit is not None
    assert (audit.action, audit.to_config_id) == ("discard", candidate["id"])
    assert error_code(admin.post("/api/configs/discard"), 409) == "candidate_missing"
    assert ok(admin.get("/api/configs/history"))["entries"][0]["action"] == "discard"


def test_discard_takes_back_settings_and_rules(admin: TestClient, db_session: Session) -> None:
    original = state(admin)["active"]
    batch(admin, db_session)
    mine(admin)
    hints = listed(admin, "category_hint")
    assert hints
    for row in hints:
        accept(admin, row)
    ok(admin.patch("/api/settings/general", json={"company_domains": ["customer.example"]}))
    keyword = {"action": "block", "target": "keyword", "value": "Flash Sale"}
    ok(admin.post("/api/settings/filters", json=keyword), 201)
    ok(admin.put("/api/settings/priorities/inquiry", json={"priority": "high"}))
    group = {"address": "billing@example.com", "name": "Billing"}
    ok(admin.post("/api/settings/groups", json=group), 201)

    result = ok(admin.post("/api/configs/discard"))
    assert (result["active"]["id"], result["unresolved"]) == (original["id"], [])
    # Nothing is left in the working copy to build a candidate from.
    assert ok(admin.post("/api/configs/candidates/from-settings"), 201)["id"] == original["id"]
    assert state(admin)["candidate"] is None
    assert all(g["address"] != group["address"] for g in ok(admin.get("/api/settings/groups")))
    assert {r["status"] for r in listed(admin, "category_hint")} == {"revoked"}


def test_discard_disables_a_group_in_use_and_reports_it(
    admin: TestClient, db_session: Session
) -> None:
    body = {"address": "billing@example.com", "name": "Billing"}
    group = ok(admin.post("/api/settings/groups", json=body), 201)
    (thread_id,) = prepare(db_session, quote())
    message = db_session.scalar(select(Message).where(Message.thread_id == thread_id))
    assert message is not None
    db_session.add(
        MessageGroup(
            message_id=message.id, mail_group_id=group["id"], matched_by=GroupMatch.LIST_ID
        )
    )
    db_session.flush()

    result = ok(admin.post("/api/configs/discard"))
    assert [c["path"] for c in result["unresolved"]] == [["groups", body["address"]]]
    (row,) = [g for g in ok(admin.get("/api/settings/groups")) if g["id"] == group["id"]]
    assert row["enabled"] is False
    assert state(admin)["candidate"] is None


def test_viewers_cannot_read_or_act(api: TestClient, db_session: Session, runner: Runner) -> None:
    assert api.get("/api/evaluations/comparison").status_code == 401
    sign_in(api, db_session, UserRole.VIEWER)
    for path in (
        "/api/evaluations/comparison",
        "/api/evaluations",
        "/api/batch-jobs",
        "/api/reprocess/proposals",
        "/api/metrics/trend",
        "/api/metrics/operations",
        "/api/configs/history",
        "/api/suggestions",
    ):
        assert api.get(path).status_code == 403, path
    window = {"date_from": "2026-11-01", "date_to": "2026-11-02"}
    for path, body in [
        ("/api/evaluations", {"target": "active"}),
        ("/api/reprocess", window),
        ("/api/batch-jobs/1/cancel", None),
        ("/api/reprocess/proposals/1/apply", None),
        ("/api/reprocess/proposals/1/discard", None),
        ("/api/configs/discard", None),
        ("/api/suggestions/1/revoke", None),
    ]:
        assert api.post(path, json=body).status_code == 403, path
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.ADMIN)
    assert api.get("/api/metrics/trend", params={"weeks": 0}).status_code == 422
    assert api.get("/api/metrics/trend", params={"weeks": 27}).status_code == 422
