"""Custom categories stay out of the active catalog until a signed activation."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.learning.catalog import offered_categories
from app.llm.prompt import build_messages, load_prompt_rules
from app.models import EffectiveConfig, EvalRun
from app.pipeline.classify import ClassificationPolicy
from tests.api_utils import sign_in
from tests.test_classify import (
    VALID,
    Recorder,
    classification,
    classify_local,
    prepare,
    quote,
    set_platform,
)

RENEWAL = {
    "code": "renewal",
    "name": "Renewal",
    "name_zh": "续费",
    "description_en": "Requests to renew a contract.",
    "description_zh": "续约请求。",
}


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api


def test_a_new_category_is_inactive_until_a_signed_activation(
    admin: TestClient, db_session: Session, monkeypatch
) -> None:
    set_platform(monkeypatch, {"renewal": 0.9})
    original = ok(admin.get("/api/configs"))["active"]
    before = {item["code"]: item["id"] for item in ok(admin.get("/api/categories"))}
    created = ok(admin.post("/api/categories", json=RENEWAL), 201)
    assert created["active"] is False
    assert created["code"] == "renewal"
    after = {item["code"]: item["id"] for item in ok(admin.get("/api/categories"))}
    assert after["renewal"] == created["id"]
    assert all(after[code] == before[code] for code in before)

    configs = ok(admin.get("/api/configs"))
    assert _codes(configs["active"]) == _codes(original)
    assert "renewal" in _codes(configs["candidate"])
    assert "Requests to renew a contract." in _descriptions(configs["candidate"])
    assert "renewal" not in _daily_codes(admin)
    assert _error(admin.get("/api/threads", params={"category": "renewal"}), 422) == (
        "category_inactive"
    )

    (thread_id,) = prepare(db_session, quote())
    active = db_session.get(EffectiveConfig, configs["active"]["id"])
    refused = {**VALID, "category": "renewal"}
    classify_local(
        db_session,
        [thread_id],
        client=Recorder(refused, refused),
        policy=ClassificationPolicy(),
    )
    stored = classification(db_session, thread_id)
    assert stored.needs_review is True
    assert stored.category.code == "unclassified"
    assert "renewal" not in {item.code for item in offered_categories(db_session, active)}

    signed = _activate(admin, db_session, configs["active"]["id"], configs["candidate"]["id"])
    assert signed["active"]["content_hash"] == configs["candidate"]["content_hash"]
    listed = {item["code"]: item for item in ok(admin.get("/api/categories"))}
    assert listed["renewal"]["active"] is True

    (renewal_id,) = prepare(db_session, quote(rfc_message_id="<renewal@x>"))
    model = Recorder(refused)
    classify_local(db_session, [renewal_id], client=model, policy=ClassificationPolicy())
    assert classification(db_session, renewal_id).category_id == created["id"]
    (request,) = model.requests
    prompt = build_messages(request, load_prompt_rules())
    assert RENEWAL["description_en"] in prompt[0]["content"]
    assert "renewal" in _daily_codes(admin)
    assert [
        row["id"] for row in ok(admin.get("/api/threads", params={"category": "renewal"}))["items"]
    ] == [renewal_id]

    restored = ok(admin.post("/api/configs/rollback", json={"effective_config_id": original["id"]}))
    assert restored["active"]["content_hash"] == original["content_hash"]
    db_session.expire_all()
    rolled = {item["code"]: item for item in ok(admin.get("/api/categories"))}
    assert rolled["renewal"]["archived"] is True
    assert rolled["renewal"]["active"] is False
    assert rolled["quote_new"]["id"] == before["quote_new"]
    assert "renewal" not in _daily_codes(admin)
    assert ok(admin.get(f"/api/threads/{renewal_id}"))["category"] == "renewal"
    (new_id,) = prepare(db_session, quote(rfc_message_id="<after-rollback@x>"))
    classify_local(
        db_session, [new_id], client=Recorder(refused, refused), policy=ClassificationPolicy()
    )
    assert classification(db_session, new_id).category.code == "unclassified"


def test_archive_waits_for_activation_and_keeps_the_old_result(
    admin: TestClient, db_session: Session, monkeypatch
) -> None:
    set_platform(monkeypatch, {"demo": 0.9})
    original = ok(admin.get("/api/configs"))["active"]
    (thread_id,) = prepare(db_session, quote())
    classify_local(
        db_session,
        [thread_id],
        client=Recorder({**VALID, "category": "demo"}),
        policy=ClassificationPolicy(),
    )
    demo = next(item for item in ok(admin.get("/api/categories")) if item["code"] == "demo")
    reserved = next(item for item in ok(admin.get("/api/categories")) if item["reserved"])

    assert _error(admin.post(f"/api/categories/{reserved['id']}/archive"), 409) == (
        "category_reserved"
    )
    renamed = admin.patch(
        f"/api/categories/{reserved['id']}", json={"name": "Something else", "name_zh": "其他"}
    )
    assert _error(renamed, 409) == "category_reserved"

    archived = ok(admin.post(f"/api/categories/{demo['id']}/archive"))
    assert archived["archived"] is True and archived["active"] is True
    configs = ok(admin.get("/api/configs"))
    assert "demo" in _codes(configs["active"])
    assert "demo" not in _codes(configs["candidate"])
    assert "demo" in _overview_codes(admin)

    signed = _activate(admin, db_session, configs["active"]["id"], configs["candidate"]["id"])
    assert "demo" not in _codes(signed["active"])
    assert "demo" not in _overview_codes(admin)
    detail = ok(admin.get(f"/api/threads/{thread_id}"))
    assert detail["category"] == "demo"
    assert _error(admin.get("/api/threads", params={"category": "demo"}), 422) == (
        "category_inactive"
    )

    restored = ok(admin.post("/api/configs/rollback", json={"effective_config_id": original["id"]}))
    assert restored["active"]["content_hash"] == original["content_hash"]
    db_session.expire_all()
    demo_again = next(item for item in ok(admin.get("/api/categories")) if item["code"] == "demo")
    assert demo_again["archived"] is False and demo_again["active"] is True


def test_reorder_and_description_edits_enter_the_candidate(admin: TestClient) -> None:
    rows = ok(admin.get("/api/categories"))
    quote = next(item for item in rows if item["code"] == "quote_new")
    updated = ok(
        admin.patch(
            f"/api/categories/{quote['id']}",
            json={"description_en": "A new purchase quote.", "description_zh": "新购报价。"},
        )
    )
    assert updated["description_en"] == "A new purchase quote."
    candidate = ok(admin.get("/api/configs"))["candidate"]
    stored = next(
        item
        for item in candidate["snapshot"]["pipeline"]["categories"]
        if item["code"] == "quote_new"
    )
    assert stored["description"] == "A new purchase quote."
    assert stored["description_zh"] == "新购报价。"

    ordered = list(reversed([item["id"] for item in rows]))
    result = ok(admin.put("/api/categories/order", json={"ids": ordered}))
    assert [item["id"] for item in result] == ordered
    assert _error(admin.put("/api/categories/order", json={"ids": ordered[:-1]}), 409) == (
        "category_order"
    )


def _activate(api: TestClient, session: Session, active_id: int, candidate_id: int) -> dict:
    baseline, proposed = _runs(session, active_id, candidate_id)
    refused = api.post(
        "/api/configs/activate",
        json={"baseline_run_id": baseline.id, "candidate_run_id": proposed.id},
    )
    assert _error(refused, 409) == "needs_signature"
    return ok(
        api.post(
            "/api/configs/activate",
            json={
                "baseline_run_id": baseline.id,
                "candidate_run_id": proposed.id,
                "signature": "The new category has no held-out cases yet.",
            },
        )
    )


def _runs(session: Session, active_id: int, candidate_id: int) -> tuple[EvalRun, EvalRun]:
    shared = {
        "macro_f1": 1.0,
        "parsing_pass_rate": 1.0,
        "recall": {"quote_new": 1.0},
        "confusion": {},
        "case_count": 0,  # These fixed gate metrics have no stored case rows.
    }
    baseline = EvalRun(effective_config_id=active_id, ad_false_kill_rate=0.0, **shared)
    proposed = EvalRun(effective_config_id=candidate_id, ad_false_kill_rate=0.0, **shared)
    session.add_all([baseline, proposed])
    session.flush()
    return baseline, proposed


def _codes(config: dict) -> set[str]:
    return {item["code"] for item in config["snapshot"]["pipeline"]["categories"]}


def _descriptions(config: dict) -> set[str]:
    return {item["description"] for item in config["snapshot"]["pipeline"]["categories"]}


def _overview_codes(api: TestClient) -> set[str]:
    return {item["category"] for item in ok(api.get("/api/overview"))["categories"]}


def _daily_codes(api: TestClient) -> set[str]:
    body = ok(api.get("/api/digests/daily", params={"date": "2026-11-02"}))
    return {item["category"] for item in body["category_counts"]}


def ok(response, status: int = 200):
    assert response.status_code == status, response.text
    return response.json()


def _error(response, status: int) -> str:
    assert response.status_code == status, response.text
    return response.json()["error"]["details"][0]["code"]
