"""End-to-end checks of assignment grants, independent votes and resumable progress."""

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.access import can_see_thread, load_access
from app.models import Annotation, AnnotationAssignment, AppUser
from app.models.enums import UserRole
from tests.api_utils import ADMIN, VIEWER, add_user, seed_threads, sign_in, thread_of
from tests.db_utils import alembic_config
from tests.test_classify import classification, prepare
from tests.test_independent_annotations import login
from tests.test_threads import at, reply
from tests.test_users_api import company

ROOT = "/api/annotations/assignments"
ALICE = "alice@example.com"
BOB = "bob@example.com"
LABEL = {
    "stage": "classification",
    "field": "business_label",
    "is_license": False,
    "value": "inquiry",
    "reason": "SSO question",
}


@pytest.fixture
def work(api: TestClient, db_session: Session) -> dict:
    company(api)
    seed_threads(db_session)
    admin = sign_in(api, db_session)
    alice = add_user(db_session, ALICE, UserRole.ANNOTATOR)
    bob = add_user(db_session, BOB, UserRole.ANNOTATOR)
    return {
        "admin": admin.id,
        "alice": alice.id,
        "bob": bob.id,
        "first": thread_of(db_session, "<i@x>"),
        "second": thread_of(db_session, "<q@x>"),
    }


def request(work: dict, **changes) -> dict:
    return {
        "batch": "  A  ",
        "assignee_ids": [work["alice"]],
        "thread_ids": [work["first"]],
        **changes,
    }


def allocate(api: TestClient, work: dict, **changes) -> list[int]:
    response = api.post(ROOT, json=request(work, **changes))
    assert response.status_code == 201, response.text
    return response.json()["ids"]


def progress(api: TestClient, **filters) -> dict:
    response = api.get(ROOT, params=filters)
    assert response.is_success, response.text
    return response.json()


def test_only_current_assignments_and_cleaned_messages(api: TestClient, work: dict) -> None:
    (mine,) = allocate(api, work)
    (other,) = allocate(
        api, work, assignee_ids=[work["bob"]], thread_ids=[work["second"]], batch="B"
    )
    login(api, ALICE)
    assert api.get("/api/me").json()["role"] == "annotator"
    page = progress(api)
    assert page["total"] == 1 and [b["name"] for b in page["batches"]] == ["A"]
    assert page["suggested_batch"] is None
    assert page["items"][0]["business_line"] is None
    batch_id = page["batches"][0]["id"]
    assert api.patch(f"{ROOT}/batches/{batch_id}", json={"name": "Hidden"}).status_code == 403
    assert page["next_thread_id"] == work["first"] and page["next_assignment_id"] == mine
    task = api.get(f"{ROOT}/{mine}").json()
    assert task["mine"] is None and task["review_status"] == "unlabeled"
    assert task["predictions"] == {"platform": None, "license": None}
    assert task["assigned_at"] and task["assigned_by_id"] == work["admin"]
    assert "inquiry" in {option["code"] for option in task["categories"]}
    turn = task["messages"][0]
    assert set(turn) == {"id", "sender_kind", "internal_date", "cleaned_body"}
    assert "SSO" in turn["cleaned_body"] and "earlier" not in turn["cleaned_body"]
    assert api.get(f"{ROOT}/{other}").status_code == 404
    assert api.post(f"{ROOT}/{other}/label", json=LABEL).status_code == 404
    assert api.get(ROOT, params={"assignee_id": work["bob"]}).status_code == 403
    assert progress(api, batch="B")["total"] == 0
    for url in (
        "/api/threads",
        f"/api/threads/{work['first']}",
        f"/api/threads/{work['second']}",
        f"/api/threads/{work['first']}/annotations",
        "/api/users",
        "/api/annotations/threads",
        f"/api/annotations/threads/{work['first']}",
        "/api/annotations/export",
        "/api/settings/general",
        "/api/configs",
    ):
        assert api.get(url).status_code == 403, url
    for url in (
        ROOT,
        f"{ROOT}/reassign",
        f"/api/threads/{work['first']}/annotations",
        "/api/configs/activate",
        "/api/annotations/1/confirm",
        "/api/annotations/1/adjudicate",
    ):
        assert api.post(url, json=LABEL).status_code == 403, url
    assert api.patch("/api/settings/general", json={}).status_code == 403
    correction = {"stage": "classification", "field": "category", "value": "demo"}
    assert api.post(f"{ROOT}/{mine}/label", json=correction).status_code == 403
    assert api.post(f"{ROOT}/{mine}/label", json={**LABEL, "value": "reset"}).status_code == 422
    assert progress(api)["labeled"] == 0


def test_assignment_order_resumes_saved_or_next_visible_task(api: TestClient, work: dict) -> None:
    first, second = allocate(api, work, thread_ids=[work["first"], work["second"]])
    (foreign,) = allocate(api, work, assignee_ids=[work["bob"]], batch="B")
    login(api, ALICE)
    params = {"order": "assigned", "page_size": 1}
    assert progress(api, anchor=second, **params)["page"] == 2
    assert progress(api, anchor="next", **params)["page"] == 1
    api.post(f"{ROOT}/{first}/label", json=LABEL).raise_for_status()
    assert progress(api, **params)["items"][0]["id"] == first
    for anchor in ("next", foreign):
        result = progress(api, anchor=anchor, **params)
        assert result["total"] == 2 and result["labeled"] == 1
        assert result["page"] == 2 and result["items"][0]["id"] == second
    filtered = progress(api, anchor=first, status="unlabeled", **params)
    assert filtered["page"] == 1 and filtered["items"][0]["id"] == second
    updated = {**LABEL, "reason": "  Revised explanation  "}
    api.post(f"{ROOT}/{first}/label", json=updated).raise_for_status()
    assert api.get(f"{ROOT}/{first}").json()["mine"]["reason"] == "Revised explanation"
    assert progress(api, **params)["labeled"] == 1


def test_legacy_prediction_is_filtered_and_only_matches_current_input(
    api: TestClient, work: dict, db_session: Session
) -> None:
    (task,) = allocate(api, work)
    row = classification(db_session, work["first"])
    row.platform_result = {
        "code": "demo",
        "coordinated_code": "quote_new",
        "scores": {"demo": 0.76, "inquiry": 1.2, "invoice_new": True, "other": 0.1},
        "diagnostics": "not a feature",
    }
    db_session.flush()
    path = f"/api/annotations/threads/{work['first']}"
    expected = {
        "platform": {"code": "demo", "scores": {"demo": 0.76}, "unit": "probability"},
        "license": None,
    }
    assert api.get(path).json()["predictions"] == expected
    assert api.get("/api/annotations/threads/9999999").status_code == 404
    login(api, ALICE)
    data = api.get(f"{ROOT}/{task}").json()
    assert data["predictions"] == expected
    assert data["review_status"] == "unlabeled" and data["mine"] is None
    prepare(db_session, reply("<new@x>", at(4, 9), "<i@x>", body_text="New question"))
    assert api.get(f"{ROOT}/{task}").json()["predictions"] == {"platform": None, "license": None}


def test_filter_resume_and_explicit_completion_per_batch(
    api: TestClient, work: dict, db_session: Session
) -> None:
    threads = [work["first"], work["second"]]
    first, second = allocate(api, work, thread_ids=[*threads, threads[0]])
    batch_id = progress(api)["batches"][0]["id"]
    assert allocate(api, work, batch=None, batch_id=batch_id, thread_ids=threads) == []
    (third,) = allocate(api, work, batch="B")
    login(api, ALICE)
    page = progress(api, batch_id=batch_id, page_size=1, page=2)
    assert page["total"] == 2 and page["result_counts"]["unlabeled"] == 2
    assert progress(api, business_line="platform")["total"] == 0
    assert page["items"][0]["id"] == second and page["next_assignment_id"] == first
    for _ in range(2):
        assert api.post(f"{ROOT}/{first}/label", json=LABEL).json()["labeled"]
    api.post("/api/auth/logout").raise_for_status()
    assert api.get(ROOT).status_code == 401
    login(api, ALICE)
    page = progress(api, batch="A")
    assert page["labeled"] == 1 and page["next_thread_id"] == work["second"]
    assert page["next_assignment_id"] == second == page["items"][0]["id"]
    pending = progress(api, status="unlabeled", batch_id=batch_id)
    assert pending["total"] == 1 and pending["next_assignment_id"] == second
    assert progress(api, status="unlabeled", business_line="platform")["total"] == 0
    assert progress(api, business_line="license")["labeled"] == 0
    assert api.get(f"{ROOT}/{third}").json()["mine"]["reason"] == LABEL["reason"]
    api.post(f"{ROOT}/{third}/label", json=LABEL).raise_for_status()
    assert len(db_session.scalars(select(Annotation)).all()) == 1
    api.post(
        f"{ROOT}/{second}/label", json={**LABEL, "is_license": True, "value": "trial"}
    ).raise_for_status()
    done = progress(api)
    assert done["total"] == done["labeled"] == 3
    assert done["result_counts"] == {"platform": 2, "license": 1, "unlabeled": 0, "disputed": 0}
    assert progress(api, business_line="license")["items"][0]["id"] == second
    assert progress(api, batch="B", business_line="platform")["total"] == 1
    assert done["next_assignment_id"] is None and done["next_thread_id"] is None


def test_review_follows_decision_without_exposing_other_votes(api: TestClient, work: dict) -> None:
    a, b = allocate(api, work, assignee_ids=[work["alice"], work["bob"]])
    login(api, ALICE)
    api.post(f"{ROOT}/{a}/label", json=LABEL).raise_for_status()
    login(api, BOB)
    assert progress(api)["labeled"] == 0
    task = api.get(f"{ROOT}/{b}").json()
    assert task["mine"] is None and task["review_status"] == "unlabeled"
    assert task["business_line"] is None
    assert progress(api, business_line="platform")["total"] == 0
    other = {**LABEL, "is_license": True, "value": "activation", "reason": "Private vote"}
    assert api.post(f"{ROOT}/{b}/label", json=other).json()["review_status"] == "disputed"
    login(api, ADMIN)
    assert progress(api)["labeled"] == 2
    assert progress(api, status="disputed")["total"] == 2
    assert progress(api)["result_counts"] == {
        "platform": 0,
        "license": 0,
        "unlabeled": 0,
        "disputed": 2,
    }
    queue = "/api/annotations/threads"
    assert api.get(queue, params={"q": "Inquiry"}).json()["result_counts"]["disputed"] == 1
    assert api.get(queue, params={"business_line": "license"}).json()["total"] == 0
    votes = api.get(f"/api/threads/{work['first']}/annotations?view=labels").json()["items"]
    assert len(votes) == 2
    api.post(f"/api/annotations/{votes[0]['id']}/adjudicate").raise_for_status()
    assert progress(api, assignee_id=work["bob"])["reviewed"] == 1
    assert progress(api, status="disputed")["total"] == 0
    assert progress(api, status="reviewed", business_line="license")["total"] == 2
    assert progress(api, business_line="license")["reviewed"] == 2
    assert progress(api, business_line="platform")["total"] == 0
    matches = api.get(queue, params={"business_line": "license", "status": "reviewed"}).json()
    assert matches["total"] == matches["result_counts"]["license"] == 1
    assert matches["items"][0]["business_line"] == "license"
    login(api, ALICE)
    task = api.get(f"{ROOT}/{a}")
    assert "Private vote" not in task.text and task.json()["mine"]["value"] == "inquiry"
    assert api.post(f"{ROOT}/{a}/label", json=LABEL).json()["reviewed"]
    assert progress(api)["reviewed"] == 1
    api.post(f"{ROOT}/{a}/label", json={**LABEL, "value": "demo"}).raise_for_status()
    assert progress(api)["reviewed"] == 0
    assert progress(api)["result_counts"]["disputed"] == 1


def test_transfer_is_atomic_and_preserves_history(
    api: TestClient, work: dict, db_session: Session
) -> None:
    a, b = allocate(api, work, thread_ids=[work["first"], work["second"]])
    allocate(
        api,
        work,
        batch=None,
        batch_id=progress(api)["batches"][0]["id"],
        assignee_ids=[work["bob"]],
        thread_ids=[work["second"]],
    )
    login(api, ALICE)
    api.post(f"{ROOT}/{a}/label", json=LABEL).raise_for_status()
    login(api, ADMIN)
    path = f"{ROOT}/reassign"
    body = {"assignment_ids": [a], "assignee_id": work["bob"]}
    assert api.post(path, json={**body, "assignment_ids": [a, b]}).status_code == 409
    assert progress(api, assignee_id=work["alice"])["total"] == 2
    (new,) = api.post(path, json=body).json()["ids"]
    assert api.post(path, json=body).status_code == 409
    old = db_session.get_one(AnnotationAssignment, a)
    assert old.released_at and old.assignee_id == work["alice"]
    assert db_session.get_one(Annotation, old.annotation_id).status == "active"
    login(api, ALICE)
    assert progress(api)["next_assignment_id"] == b
    assert api.get(f"{ROOT}/{a}").status_code == 404
    assert api.post(f"{ROOT}/{a}/label", json=LABEL).status_code == 404
    login(api, BOB)
    assert progress(api)["labeled"] == 0
    detail = api.get(f"{ROOT}/{new}").json()
    assert detail["thread_id"] == work["first"] and detail["mine"] is None


def test_reject_invalid_grants_and_recheck_roles(
    api: TestClient, work: dict, db_session: Session
) -> None:
    disabled = add_user(db_session, "off@example.com", UserRole.ANNOTATOR, enabled=False)
    for user_id in (work["admin"], disabled.id, 9999999):
        assert (
            api.post(ROOT, json=request(work, assignee_ids=[work["alice"], user_id])).status_code
            == 409
        )
    for change in (
        {"business_line": "other"},
        {"business_line": "platform"},
        {"batch_id": 42},
        {"batch": " "},
        {"batch": "batch\x00name"},
        {"batch": "X" * 101},
        {"thread_ids": []},
        {"assignee_ids": []},
        {"thread_ids": [1] * 101},
    ):
        assert api.post(ROOT, json=request(work, **change)).status_code == 422
    assert (
        api.post(ROOT, json=request(work, thread_ids=[work["first"], 9999999])).status_code == 404
    )
    assert progress(api)["total"] == 0
    assert api.post(ROOT, json=request(work, batch=None, batch_id=9999999)).status_code == 404
    assert api.get(ROOT, params={"batch": "bad\x00value"}).status_code == 422
    (task,) = allocate(api, work)
    assert api.patch(f"/api/users/{work['alice']}", json={"role": "viewer"}).is_success
    sign_in(api, db_session, UserRole.VIEWER)
    for email in (ALICE, VIEWER):
        login(api, email)
        assert api.get(ROOT).status_code == 403
        assert api.get(f"{ROOT}/{task}").status_code == 403
        assert api.post(f"{ROOT}/{task}/label", json=LABEL).status_code == 403
        assert api.post(ROOT, json=request(work)).status_code == 403


def test_role_change_closes_department_access_even_with_an_open_scope(
    api: TestClient, work: dict, db_session: Session
) -> None:
    viewer = sign_in(api, db_session, UserRole.VIEWER)
    thread = work["first"]
    assert api.get(f"/api/threads/{thread}").is_success
    login(api, ADMIN)
    api.patch(f"/api/users/{viewer.id}", json={"role": "annotator"}).raise_for_status()
    db_session.refresh(viewer)
    assert not can_see_thread(db_session, thread, load_access(db_session, viewer))
    login(api, VIEWER)
    assert api.get(f"/api/threads/{thread}").status_code == 403
    assert progress(api)["total"] == 0
    assert api.patch("/api/me", json={"language": "zh-CN"}).is_success
    assert api.patch("/api/me", json={"language": "en", "role": "admin"}).status_code == 422


def test_role_migration_preserves_existing_users_and_guards_downgrade(db_session: Session) -> None:
    admin = add_user(db_session, ADMIN, UserRole.ADMIN)
    viewer = add_user(db_session, VIEWER)
    config = alembic_config(db_session.connection())
    command.downgrade(config, "04dc32a2eeca")
    command.upgrade(config, "head")
    db_session.expire_all()
    assert (admin.role, viewer.role) == (UserRole.ADMIN, UserRole.VIEWER)
    annotator = add_user(db_session, ALICE, UserRole.ANNOTATOR)
    with pytest.raises(RuntimeError, match="Reassign annotator roles"):
        command.downgrade(config, "04dc32a2eeca")
    assert db_session.scalar(select(AppUser.role).where(AppUser.id == annotator.id)) == "annotator"


def test_revocation_reopens_all_affected_batches(api: TestClient, work: dict) -> None:
    (first,) = allocate(api, work)
    (second,) = allocate(api, work, batch="B")
    login(api, ALICE)
    for task in [first, second]:
        api.post(f"{ROOT}/{task}/label", json=LABEL).raise_for_status()
    login(api, ADMIN)
    api.patch(f"/api/users/{work['alice']}", json={"role": "admin"}).raise_for_status()
    login(api, ALICE)
    votes = api.get(f"/api/threads/{work['first']}/annotations?view=labels").json()["items"]
    api.post(f"/api/annotations/{votes[0]['id']}/revoke").raise_for_status()
    page = progress(api, assignee_id=work["alice"])
    assert page["labeled"] == 0 and page["next_assignment_id"] == first
    assert page["result_counts"]["platform"] == 0
    assert page["result_counts"]["unlabeled"] == 2


def test_auto_name_rename_and_append_keep_progress(api: TestClient, work: dict) -> None:
    api.patch("/api/me", json={"language": "zh-CN"}).raise_for_status()
    preview = progress(api)["suggested_batch"]
    assert preview.endswith(" 第 1 批")
    automatic = request(work)
    del automatic["batch"]
    first = api.post(ROOT, json=automatic).json()
    batch = first["batch"]
    assert batch["name"] == preview
    # A second submission from an already-open dialog gets a fresh name.
    second = api.post(ROOT, json=automatic).json()["batch"]
    assert second["name"].endswith(" 第 2 批") and batch["id"] != second["id"]
    login(api, ALICE)
    api.post(f"{ROOT}/{first['ids'][0]}/label", json=LABEL).raise_for_status()
    login(api, ADMIN)
    rename = f"{ROOT}/batches/{batch['id']}"
    assert api.patch(rename, json={"name": second["name"]}).status_code == 409
    renamed = api.patch(rename, json={"name": "  补标  "}).json()
    assert renamed == {"name": "补标", "id": batch["id"]}
    assert api.post(ROOT, json=request(work, batch="补标")).status_code == 409
    appended = api.post(
        ROOT,
        json={**automatic, "batch_id": batch["id"], "thread_ids": [work["first"], work["second"]]},
    ).json()
    assert appended["batch"] == renamed and len(appended["ids"]) == 1
    page = progress(api, batch_id=batch["id"])
    assert page["total"] == 2 and page["labeled"] == 1
    assert page["next_thread_id"] == work["second"]
    assert page["suggested_batch"].endswith(" 第 3 批")
    # A manual rename can reserve the next sequence number without creating a batch.
    api.patch(
        f"{ROOT}/batches/{second['id']}", json={"name": page["suggested_batch"]}
    ).raise_for_status()
    assert progress(api)["suggested_batch"].endswith(" 第 4 批")
    assert api.post(ROOT, json=automatic).json()["batch"]["name"].endswith(" 第 4 批")
    login(api, ALICE)
    assert progress(api, batch="补标")["labeled"] == 1


def test_candidate_filter_uses_only_current_vote_even_after_correction(
    api: TestClient, work: dict
) -> None:
    queue = "/api/annotations/threads"
    # These threads already have model predictions, but no human decisions.
    before = api.get(queue, params={"page_size": 1}).json()
    assert before["result_counts"]["unlabeled"] == before["total"] > 1
    assert api.get(queue, params={"business_line": "platform"}).json()["total"] == 0
    path = f"/api/threads/{work['first']}/annotations"
    api.post(path, json={**LABEL, "value": "unclassified", "is_license": True}).raise_for_status()
    assert api.get(queue, params={"business_line": "license"}).json()["total"] == 1
    api.post(path, json=LABEL).raise_for_status()
    assert api.get(queue, params={"business_line": "license"}).json()["total"] == 0
    matches = api.get(queue, params={"business_line": "platform", "q": "Inquiry"}).json()
    assert matches["total"] == 1 and matches["items"][0]["id"] == work["first"]
    assert matches["items"][0]["business_line"] == "platform"
    assert (
        api.get(queue, params={"business_line": "platform", "status": "unlabeled"}).json()["total"]
        == 0
    )


def test_batch_migration_keeps_distinct_old_passes(
    api: TestClient, work: dict, db_session: Session
) -> None:
    config = alembic_config(db_session.connection())
    command.downgrade(config, "c29d4f1ab6e8")
    db_session.execute(
        text("""
        INSERT INTO annotation_assignment
            (batch, business_line, thread_id, assignee_id, assigned_by_id)
        VALUES ('A', 'platform', :first, :alice, :admin),
               ('A', 'license', :first, :alice, :admin),
               ('A (2)', 'license', :first, :alice, :admin)
    """),
        work,
    )
    command.upgrade(config, "head")
    page = progress(api)
    assert page["total"] == page["result_counts"]["unlabeled"] == 3
    assert {batch["name"] for batch in page["batches"]} == {"A", "A (2)", "A (3)"}
    assert all(item["business_line"] is None for item in page["items"])


def test_late_thread_merge_preserves_work_and_deduplicates_assignments(
    api: TestClient, work: dict, db_session: Session
) -> None:
    allocate(
        api,
        work,
        thread_ids=[work["first"], work["second"]],
        assignee_ids=[work["alice"], work["bob"]],
    )
    login(api, ALICE)
    second = progress(api)["items"][1]["id"]
    api.post(f"{ROOT}/{second}/label", json=LABEL).raise_for_status()
    prepare(
        db_session, reply("<bridge@x>", at(4, 9), "<i@x>", "<q@x>", body_text="Joining threads")
    )
    page = progress(api)
    assert page["total"] == page["labeled"] == 1
    assert page["items"][0]["thread_id"] == thread_of(db_session, "<bridge@x>")
    login(api, BOB)
    assert progress(api)["total"] == 1 and progress(api)["labeled"] == 0
