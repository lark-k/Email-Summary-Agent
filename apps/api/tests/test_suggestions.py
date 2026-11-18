from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from structlog.testing import capture_logs

from app.core.config import Settings
from app.learning.configs import cleaning_rules
from app.learning.suggestions import mine_suggestions
from app.llm.prompt import PromptRules, system_prompt
from app.models import Annotation, ConfigState, EffectiveConfig, Message, Suggestion
from app.models.enums import UserRole
from app.pipeline.cleaning import clean_body
from app.worker.jobs import JobContext
from app.worker.tasks import suggestion_job
from tests.api_utils import sign_in
from tests.db_utils import alembic_config
from tests.test_annotation_confirmations import confirm
from tests.test_annotations_api import annotate, revoke
from tests.test_classify import prepare
from tests.test_llm_prompt import request
from tests.test_threads import at, msg

SETTINGS = Settings(_env_file=None)
TAIL = "This message is intended exclusively for the addressed recipient."


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def correction(
    api: TestClient,
    session: Session,
    key: str,
    *,
    field: str = "category",
    value: Any = "demo",
    old: Any = "quote_new",
    sender: str = "buyer@customer.example",
    purpose: str | None = "example",
    tail: str = TAIL,
) -> dict:
    body = "Please arrange a demonstration for our team."
    if field == "cleaned_body":
        body += "\n" + tail
    (thread_id,) = prepare(
        session, msg(f"<{key}@x>", at(2, 9), from_address=sender, body_text=body)
    )
    data = {"thread": thread_id}
    if field == "cleaned_body":
        message = session.scalar(select(Message).where(Message.thread_id == thread_id))
        result = annotate(api, data, field, body.split("\n")[0], message_id=message.id)
    else:
        if old is not None:
            annotate(api, data, field, old)
        result = annotate(api, data, field, value)
    if purpose is not None:
        confirm(api, result, purpose)
    return result


def mine(api: TestClient) -> dict:
    response = api.post("/api/suggestions/mine")
    assert response.status_code == 200, response.text
    return response.json()


def listed(api: TestClient, kind: str | None = None, status: str | None = None) -> list[dict]:
    params = {k: v for k, v in {"kind": kind, "status": status}.items() if v is not None}
    response = api.get("/api/suggestions", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def state(api: TestClient) -> dict:
    return api.get("/api/configs").json()


def accept(api: TestClient, row: dict, **body: Any) -> dict:
    response = api.post(f"/api/suggestions/{row['id']}/accept", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def batch(api: TestClient, session: Session, **values: Any) -> list[dict]:
    return [correction(api, session, f"item-{i}", **values) for i in range(3)]


def test_thresholds_distinct_threads_and_deterministic_reruns(
    admin: TestClient, db_session: Session
) -> None:
    first = correction(admin, db_session, "one")
    assert mine(admin)["created"] == 0
    confirm(admin, first, "example")
    correction(admin, db_session, "two")
    assert mine(admin)["created"] == 0
    correction(admin, db_session, "three")
    assert mine(admin)["created"] == 3  # sender hint, domain hint, category distinction
    before = listed(admin)
    assert {r["support_count"] for r in before} == {3}
    assert mine(admin) == {"created": 0, "refreshed": 3, "stale": 0}
    assert {r["id"] for r in listed(admin)} == {r["id"] for r in before}
    for row in before:
        assert len({e["thread_id"] for e in row["evidence"]}) == 3


@pytest.mark.parametrize(
    ("value", "old", "action"), [(True, False, "block"), (False, True, "allow")]
)
def test_filter_suggestions_require_acceptance_and_change_only_candidate(
    admin: TestClient, db_session: Session, value: bool, old: bool, action: str
) -> None:
    baseline = state(admin)["active"]
    batch(admin, db_session, field="is_marketing", value=value, old=old)
    before = state(admin)
    mine(admin)
    assert state(admin) == before
    (row,) = listed(admin, "domain_filter")
    assert row["payload"] == {"target": "domain", "value": "customer.example", "action": action}
    with capture_logs() as logs:
        result = accept(admin, row, note="Reviewed evidence")
    after = state(admin)
    assert after["active"] == baseline
    key = "blocked_domains" if action == "block" else "allowed_domains"
    assert after["candidate"]["snapshot"]["filters"][key] == ["customer.example"]
    assert result["effective_config_id"] == after["candidate"]["id"]
    assert result["decided_by_id"] is not None and result["decided_at"]
    assert "Please arrange" not in str(logs) and "Reviewed evidence" not in str(logs)
    assert accept(admin, row)["id"] == result["id"]
    assert state(admin) == after


def test_category_hints_are_weak_matched_rules_preserved_by_later_settings(
    admin: TestClient, db_session: Session
) -> None:
    baseline = state(admin)["active"]
    batch(admin, db_session)
    mine(admin)
    row = next(r for r in listed(admin, "category_hint") if r["payload"]["target"] == "domain")
    accept(admin, row)
    before = state(admin)["candidate"]
    hints = before["snapshot"]["pipeline"]["prompt_rules"]["category_hints"]
    assert hints == [row["payload"]]
    rules = PromptRules.model_validate(before["snapshot"]["pipeline"]["prompt_rules"])
    unrelated = system_prompt(request(), rules)
    assert "Historical correction hints" not in unrelated
    original = request()
    customer = original.messages[0].model_copy(update={"sender_address": "new@customer.example"})
    matched = original.model_copy(update={"messages": (customer,)})
    prompt = system_prompt(matched, rules)
    assert "Historical correction hints" in prompt and "weak priors only" in prompt
    assert state(admin)["active"] == baseline
    response = admin.post(
        "/api/settings/filters",
        json={"action": "block", "target": "domain", "value": "ads.example"},
    )
    assert response.status_code == 201, response.text
    later = state(admin)["candidate"]
    assert later["snapshot"]["pipeline"]["prompt_rules"]["category_hints"] == hints
    assert later["example_set_version_id"] == before["example_set_version_id"]


def test_distinction_attaches_redacted_examples_and_admin_rule_is_versioned(
    admin: TestClient, db_session: Session
) -> None:
    batch(admin, db_session)
    mine(admin)
    (row,) = listed(admin, "distinction")
    detail = admin.get(f"/api/suggestions/{row['id']}").json()
    assert len(detail["examples"]) == 3
    assert {e["category"] for e in detail["examples"]} == {"demo"}
    rule = "Choose demo for a demonstration request; quote_new for a first price request."
    result = accept(admin, row, rule=rule)
    assert result["payload"] == row["payload"]
    assert result["accepted_payload"]["rule"] == rule
    candidate = state(admin)["candidate"]["snapshot"]
    rules = PromptRules.model_validate(candidate["pipeline"]["prompt_rules"])
    assert any(d.rule == rule for d in rules.distinctions)
    assert (
        admin.post(f"/api/suggestions/{row['id']}/accept", json={"rule": "Different"}).status_code
        == 409
    )
    assert admin.post(f"/api/suggestions/{row['id']}/reject").status_code == 409


def test_cleaning_proposal_is_literal_and_has_no_live_effect(
    admin: TestClient, db_session: Session
) -> None:
    batch(
        admin, db_session, field="cleaned_body", tail="Confidential notice [v1]. Do not distribute."
    )
    mine(admin)
    (row,) = listed(admin, "cleaning_rule")
    before = state(admin)["active"]["snapshot"]
    body = "A real customer request.\n" + row["payload"]["literal"]
    assert row["payload"]["literal"] in clean_body(body, None, cleaning_rules(before)).text
    accept(admin, row)
    after = state(admin)
    assert after["active"]["snapshot"] == before
    assert (
        clean_body(body, None, cleaning_rules(after["candidate"]["snapshot"])).text
        == "A real customer request."
    )
    similar = body.replace("[v1]", "xv1y")
    assert "xv1y" in clean_body(similar, None, cleaning_rules(after["candidate"]["snapshot"])).text
    assert admin.post("/api/configs/candidates/from-settings").status_code == 201
    assert (
        clean_body(body, None, cleaning_rules(state(admin)["candidate"]["snapshot"])).text
        == "A real customer request."
    )


@pytest.mark.parametrize(
    "tail",
    [
        "Contact jane@example.com for confidential information.",
        "Reference order: AB123 for all correspondence.",
    ],
)
def test_cleaning_suggestions_do_not_persist_identifiers(
    admin: TestClient, db_session: Session, tail: str
) -> None:
    batch(admin, db_session, field="cleaned_body", tail=tail)
    mine(admin)
    assert listed(admin, "cleaning_rule") == []


@pytest.mark.parametrize("invalid", ["pending", "eval_case", "withdrawn", "revoked", "old"])
def test_ineligible_annotations_are_not_mined(
    admin: TestClient, db_session: Session, invalid: str
) -> None:
    annotations = batch(
        admin,
        db_session,
        purpose=None
        if invalid == "pending"
        else "eval_case"
        if invalid == "eval_case"
        else "example",
    )
    for annotation in annotations:
        if invalid == "withdrawn":
            assert admin.post(f"/api/annotations/{annotation['id']}/unconfirm").status_code == 200
        elif invalid == "revoked":
            revoke(admin, annotation)
        elif invalid == "old":
            db_session.execute(
                update(Annotation)
                .where(Annotation.id == annotation["id"])
                .values(created_at=datetime.now(UTC) - timedelta(days=31))
            )
    mine(admin)
    assert listed(admin) == []


def test_acceptance_rechecks_evidence_and_mining_marks_stale_then_recovers(
    admin: TestClient, db_session: Session
) -> None:
    annotations = batch(admin, db_session)
    mine(admin)
    row = listed(admin)[0]
    assert admin.post(f"/api/annotations/{annotations[0]['id']}/unconfirm").status_code == 200
    baseline = state(admin)
    response = admin.post(f"/api/suggestions/{row['id']}/accept")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"][0]["code"] == "suggestion_evidence_stale"
    assert state(admin) == baseline
    assert mine(admin)["stale"] == 3
    assert {r["status"] for r in listed(admin)} == {"stale"}
    confirm(admin, annotations[0], "example")
    assert mine(admin)["created"] == 0
    assert {r["status"] for r in listed(admin)} == {"pending"}


def test_suggestion_detail_never_returns_withdrawn_example_text(
    admin: TestClient, db_session: Session
) -> None:
    annotations = batch(admin, db_session)
    mine(admin)
    (row,) = listed(admin, "distinction")
    assert len(admin.get(f"/api/suggestions/{row['id']}").json()["examples"]) == 3
    assert admin.post(f"/api/annotations/{annotations[0]['id']}/unconfirm").status_code == 200
    detail = admin.get(f"/api/suggestions/{row['id']}").json()
    assert len(detail["examples"]) == 2
    assert annotations[0]["thread_id"] not in {e["thread_id"] for e in detail["examples"]}


def test_rejection_is_terminal_and_no_duplicate_on_rerun(
    admin: TestClient, db_session: Session
) -> None:
    batch(admin, db_session)
    mine(admin)
    row = listed(admin)[0]
    baseline = state(admin)
    response = admin.post(f"/api/suggestions/{row['id']}/reject", json={"note": "Not useful"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert admin.post(f"/api/suggestions/{row['id']}/reject").json() == response.json()
    assert admin.post(f"/api/suggestions/{row['id']}/accept").status_code == 409
    mine(admin)
    assert len(listed(admin)) == 3 and len(listed(admin, status="rejected")) == 1
    assert state(admin) == baseline


def test_mixed_votes_require_agreement(admin: TestClient, db_session: Session) -> None:
    batch(admin, db_session, field="is_marketing", value=True, old=False)
    correction(admin, db_session, "opposite", field="is_marketing", value=False, old=True)
    mine(admin)
    assert listed(admin, "domain_filter") == []
    settings = SETTINGS.model_copy(update={"suggestion_min_agreement": 0.75})
    mine_suggestions(db_session, settings)
    assert len(listed(admin, "domain_filter")) == 1


def test_filter_conflict_does_not_partially_apply(admin: TestClient, db_session: Session) -> None:
    batch(admin, db_session, field="is_marketing", value=True, old=False)
    mine(admin)
    (row,) = listed(admin, "domain_filter")
    response = admin.post(
        "/api/settings/filters",
        json={"action": "allow", "target": "domain", "value": "customer.example"},
    )
    assert response.status_code == 201
    before = state(admin)
    assert admin.post(f"/api/suggestions/{row['id']}/accept").status_code == 409
    assert state(admin) == before
    assert listed(admin, "domain_filter")[0]["status"] == "pending"


def test_permissions_paging_and_validation(api: TestClient, db_session: Session) -> None:
    for method, path in [
        ("get", "/api/suggestions"),
        ("get", "/api/suggestions/1"),
        ("post", "/api/suggestions/mine"),
        ("post", "/api/suggestions/1/accept"),
        ("post", "/api/suggestions/1/reject"),
    ]:
        assert getattr(api, method)(path).status_code == 401
    sign_in(api, db_session, UserRole.ADMIN)
    batch(api, db_session)
    mine(api)
    result = api.get("/api/suggestions?page_size=1").json()
    assert result["total"] == 3 and len(result["items"]) == 1
    row = listed(api, "category_hint")[0]
    assert api.get("/api/suggestions?kind=invalid").status_code == 422
    assert api.get("/api/suggestions/999999999").status_code == 404
    assert api.post("/api/suggestions/999999999/accept").status_code == 404
    assert (
        api.post(
            f"/api/suggestions/{row['id']}/accept", json={"rule": "Unsafe override"}
        ).status_code
        == 409
    )
    assert (
        api.post(f"/api/suggestions/{row['id']}/reject", json={"note": "x" * 1001}).status_code
        == 422
    )
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.get("/api/suggestions").status_code == 403
    assert api.get(f"/api/suggestions/{row['id']}").status_code == 403
    for path in [
        "/api/suggestions/mine",
        f"/api/suggestions/{row['id']}/accept",
        f"/api/suggestions/{row['id']}/reject",
    ]:
        assert api.post(path).status_code == 403


def test_decisions_and_proposal_are_immutable(admin: TestClient, db_session: Session) -> None:
    batch(admin, db_session)
    mine(admin)
    row = listed(admin)[0]
    with pytest.raises(IntegrityError, match="proposal is immutable"), db_session.begin_nested():
        db_session.execute(update(Suggestion).where(Suggestion.id == row["id"]).values(payload={}))
    accept(admin, row)
    with pytest.raises(IntegrityError, match="decision is immutable"), db_session.begin_nested():
        db_session.execute(
            update(Suggestion).where(Suggestion.id == row["id"]).values(status="pending")
        )
    with pytest.raises(IntegrityError, match="cannot be deleted"), db_session.begin_nested():
        db_session.execute(delete(Suggestion).where(Suggestion.id == row["id"]))


def test_worker_mines_and_reports_counts(admin: TestClient, db_session: Session) -> None:
    from types import SimpleNamespace

    batch(admin, db_session)
    factory = sessionmaker(bind=db_session.connection(), join_transaction_mode="create_savepoint")
    services = SimpleNamespace(factory=factory, settings=SETTINGS)
    with capture_logs() as logs:
        result = suggestion_job(services)(JobContext(1, datetime.now(UTC)))
    assert result.processed == 3 and result.details["created"] == 3
    assert "Please arrange" not in str(logs) and "buyer@customer.example" not in str(logs)
    again = suggestion_job(services)(JobContext(2, datetime.now(UTC)))
    assert again.processed == 0 and again.details["refreshed"] == 3


def test_populated_migration_roundtrip_preserves_existing_candidate(
    admin: TestClient, db_session: Session
) -> None:
    batch(admin, db_session)
    mine(admin)
    accept(admin, listed(admin, "category_hint")[0])
    before = state(admin)
    connection = db_session.connection()
    try:
        command.downgrade(alembic_config(connection), "4945cbb86b73")
        assert connection.execute(text("SELECT count(*) FROM annotation")).scalar() == 6
        assert (
            connection.execute(text("SELECT candidate_id FROM config_state")).scalar()
            == before["candidate"]["id"]
        )
    finally:
        command.upgrade(alembic_config(connection), "head")
        db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(Suggestion)) == 0
    config = db_session.get_one(EffectiveConfig, before["candidate"]["id"])
    assert config.content_hash == before["candidate"]["content_hash"]
    assert db_session.get_one(ConfigState, 1).active_id == before["active"]["id"]
