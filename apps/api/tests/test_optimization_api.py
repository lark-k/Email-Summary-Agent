import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.learning.diff import Change, snapshot_changes
from app.models.enums import UserRole
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_annotations_api import annotate, revoke


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def pending(api: TestClient, **params: object) -> dict:
    response = api.get("/api/annotations/pending", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def diff(api: TestClient, **params: object) -> dict:
    response = api.get("/api/configs/diff", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_pending_lists_unconfirmed_corrections_across_threads(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session, "one")
    data = {"thread": first["thread_id"]}
    summary = annotate(admin, data, "summary_en", "Wants a demo")
    confirm(admin, first, "eval_case")
    second = new_annotation(admin, db_session, "two", body="Another request for a demo.")
    replaced = annotate(admin, {"thread": second["thread_id"]}, "priority", "high")
    revoke(admin, replaced)

    result = pending(admin)
    assert result["total"] == 2
    assert [a["id"] for a in result["items"]] == [second["id"], summary["id"]]
    newest, oldest = result["items"]
    assert (newest["thread_purpose"], oldest["thread_purpose"]) == (None, "eval_case")
    assert oldest["thread_id"] == first["thread_id"]
    assert newest["thread_subject"] == "Quote request"
    assert [a["id"] for a in pending(admin, stage="summary")["items"]] == [summary["id"]]
    paged = pending(admin, page=2, page_size=1)
    assert (paged["total"], [a["id"] for a in paged["items"]]) == (2, [summary["id"]])


def test_pending_permissions_and_validation(api: TestClient, db_session: Session) -> None:
    assert api.get("/api/annotations/pending").status_code == 401
    assert api.get("/api/configs/diff").status_code == 401
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.get("/api/annotations/pending").status_code == 403
    assert api.get("/api/configs/diff").status_code == 403
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.ADMIN)
    assert pending(api)["items"] == []
    assert api.get("/api/annotations/pending", params={"stage": "bogus"}).status_code == 422


def test_snapshot_changes_match_records_by_id_and_compare_lists_whole() -> None:
    before = {
        "schema_version": 1,
        "groups": [
            {"id": 1, "address": "sales@example.com", "enabled": True},
            {"id": 2, "address": "old@example.com", "enabled": True},
        ],
        "filters": {"blocked_domains": ["a.example"]},
        "model": {"llm_model": "small"},
    }
    after = {
        "schema_version": 1,
        "groups": [
            {"id": 1, "address": "sales@example.com", "enabled": False},
            {"id": 3, "address": "new@example.com", "enabled": True},
        ],
        "filters": {"blocked_domains": ["a.example", "b.example"]},
        "embedding": {"model": "e5"},
    }
    assert snapshot_changes(before, before) == []
    assert snapshot_changes(before, after) == [
        Change(("embedding",), "added", after={"model": "e5"}),
        Change(
            ("filters", "blocked_domains"), "changed", ["a.example"], ["a.example", "b.example"]
        ),
        Change(("groups", "sales@example.com", "enabled"), "changed", True, False),
        Change(
            ("groups", "old@example.com"),
            "removed",
            before={"id": 2, "address": "old@example.com", "enabled": True},
        ),
        Change(
            ("groups", "new@example.com"),
            "added",
            after={"id": 3, "address": "new@example.com", "enabled": True},
        ),
        Change(("model",), "removed", before={"llm_model": "small"}),
    ]
    assert snapshot_changes({"groups": []}, {"groups": [{"id": 4}]}) == [
        Change(("groups", "#4"), "added", after={"id": 4})
    ]


def test_diff_shows_candidate_settings_against_active(admin: TestClient) -> None:
    clean = diff(admin)
    assert clean["base"] == clean["target"]
    assert (clean["changes"], clean["examples_added"], clean["examples_kept"]) == ([], [], 0)

    response = admin.post(
        "/api/settings/filters",
        json={"action": "block", "target": "domain", "value": "ads.example"},
    )
    assert response.status_code == 201, response.text
    response = admin.post(
        "/api/settings/groups", json={"address": "billing@example.com", "name": "Billing"}
    )
    assert response.status_code == 201, response.text

    result = diff(admin)
    status = admin.get("/api/configs").json()
    assert result["base"]["id"] == status["active"]["id"]
    assert result["target"]["id"] == status["candidate"]["id"]
    changes = {tuple(c["path"]): c for c in result["changes"]}
    blocked = changes[("filters", "blocked_domains")]
    assert (blocked["kind"], blocked["after"]) == ("changed", ["ads.example"])
    group = changes[("groups", "billing@example.com")]
    assert (group["kind"], group["before"], group["after"]["name"]) == ("added", None, "Billing")
    reverse = diff(admin, base_id=result["target"]["id"], target_id=result["base"]["id"])
    assert {tuple(c["path"]): c["kind"] for c in reverse["changes"]}[
        ("groups", "billing@example.com")
    ] == "removed"


def test_diff_lists_example_changes_without_withdrawn_text(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "example")
    with_example = diff(admin)
    assert with_example["changes"] == [
        {
            "path": ["example_set_version_id"],
            "kind": "changed",
            "before": None,
            "after": with_example["target"]["example_set_version_id"],
        }
    ]
    (added,) = with_example["examples_added"]
    assert added["example"]["id"] == added["example_id"]
    assert added["example"]["category"] == "demo"
    assert (with_example["examples_removed"], with_example["examples_kept"]) == ([], 0)

    response = admin.post(f"/api/annotations/{annotation['id']}/unconfirm")
    assert response.status_code == 200, response.text
    later = diff(admin, base_id=with_example["target"]["id"])
    assert later["examples_removed"] == [{"example_id": added["example_id"], "example": None}]
    assert later["examples_added"] == []


def test_diff_unknown_configs(admin: TestClient) -> None:
    assert admin.get("/api/configs/diff", params={"base_id": 999999}).status_code == 404
    assert admin.get("/api/configs/diff", params={"target_id": 999999}).status_code == 404
    assert admin.get("/api/configs/diff", params={"base_id": 0}).status_code == 422
