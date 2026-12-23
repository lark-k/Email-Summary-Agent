import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ConfigAudit, EvalRun
from tests.api_utils import sign_in


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api


def test_signature_activates_and_rollback_restores_the_hash(
    admin: TestClient, db_session: Session
) -> None:
    original = admin.get("/api/configs").json()["active"]
    assert (
        admin.patch(
            "/api/settings/general", json={"company_domains": ["customer.example"]}
        ).status_code
        == 200
    )
    candidate = admin.get("/api/configs").json()["candidate"]
    baseline, proposed = _runs(db_session, original["id"], candidate["id"])

    refused = admin.post(
        "/api/configs/activate",
        json={"baseline_run_id": baseline.id, "candidate_run_id": proposed.id},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["details"][0]["code"] == "needs_signature"
    assert admin.get("/api/configs").json()["active"]["content_hash"] == original["content_hash"]

    signed = admin.post(
        "/api/configs/activate",
        json={
            "baseline_run_id": baseline.id,
            "candidate_run_id": proposed.id,
            "signature": "Sample is too small; publishing anyway.",
        },
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["active"]["content_hash"] == candidate["content_hash"]

    restored = admin.post("/api/configs/rollback", json={"effective_config_id": original["id"]})
    assert restored.status_code == 200, restored.text
    assert restored.json()["active"]["content_hash"] == original["content_hash"]
    assert restored.json()["unresolved"] == []
    # The working copy follows, so the next change does not bring the domain back.
    general = admin.get("/api/settings/general").json()
    assert general["company_domains"] == original["snapshot"]["company_domains"]
    captured = admin.post("/api/configs/candidates/from-settings")
    assert captured.json()["id"] == original["id"]
    assert admin.get("/api/configs").json()["candidate"] is None
    db_session.expire_all()
    actions = list(db_session.scalars(select(ConfigAudit.action).order_by(ConfigAudit.id)))
    assert actions == ["gate", "activate", "rollback"]


def test_a_failed_gate_cannot_be_signed_through(admin: TestClient, db_session: Session) -> None:
    original = admin.get("/api/configs").json()["active"]
    assert (
        admin.patch(
            "/api/settings/general", json={"company_domains": ["other.example"]}
        ).status_code
        == 200
    )
    candidate = admin.get("/api/configs").json()["candidate"]
    baseline, proposed = _runs(db_session, original["id"], candidate["id"], candidate_kill=0.2)

    refused = admin.post(
        "/api/configs/activate",
        json={
            "baseline_run_id": baseline.id,
            "candidate_run_id": proposed.id,
            "signature": "Ignore the regression.",
        },
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["details"][0]["code"] == "fail"
    assert admin.get("/api/configs").json()["active"]["content_hash"] == original["content_hash"]


def _runs(
    session: Session, active_id: int, candidate_id: int, *, candidate_kill: float = 0.0
) -> tuple[EvalRun, EvalRun]:
    shared = {
        "macro_f1": 1.0,
        "parsing_pass_rate": 1.0,
        "recall": {"quote_new": 1.0},
        "confusion": {},
        "case_count": 0,  # These fixed gate metrics have no stored case rows.
    }
    baseline = EvalRun(effective_config_id=active_id, ad_false_kill_rate=0.0, **shared)
    proposed = EvalRun(
        effective_config_id=candidate_id, ad_false_kill_rate=candidate_kill, **shared
    )
    session.add_all([baseline, proposed])
    session.flush()
    return baseline, proposed
