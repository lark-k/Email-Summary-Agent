import json

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Category, Message
from app.models.enums import CategoryCode, UserRole
from tests.api_utils import ADMIN, add_user, seed_threads, sign_in, thread_of
from tests.db_utils import alembic_config
from tests.test_annotation_confirmations import confirm
from tests.test_annotations_api import annotate, detail, revoke
from tests.test_classify import prepare
from tests.test_threads import at, reply

SECOND = "other@example.com"


@pytest.fixture
def data(api: TestClient, db_session: Session) -> dict:
    seed_threads(db_session)
    sign_in(api, db_session)
    add_user(db_session, SECOND, UserRole.ADMIN, name="Other")
    thread = thread_of(db_session, "<q@x>")
    return {"thread": thread, "path": f"/api/threads/{thread}/annotations"}


def login(api: TestClient, email: str) -> None:
    assert api.post("/api/auth/login", json={"email": email}).is_success


def label(api: TestClient, data: dict, flag: bool, value: str) -> dict:
    response = api.post(
        data["path"],
        json={
            "stage": "classification",
            "field": "business_label",
            "is_license": flag,
            "value": value,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_template_independent_of_both_classifiers(
    api: TestClient, data: dict, db_session: Session
) -> None:
    correction = annotate(api, data, "category", "demo")
    before = detail(api, data)["classification"]
    for code in ["activation", "trial", "reset", "renew", "unclassified"]:
        row = label(api, data, True, code)
        assert row["is_final"] and row["review_status"] == "labeled"
        assert row["license_label"] == code
        assert row["platform_label"] is row["subtype"] is None
    for code in CategoryCode:
        row = label(api, data, False, code)
        assert row["platform_label"] == code and row["license_label"] == "unclassified"
        assert row["subtype"] == db_session.scalar(
            select(Category.name).where(Category.code == code)
        )
    assert detail(api, data)["classification"] == before
    assert api.get(data["path"], params={"view": "labels"}).json()["items"] == [row]
    assert api.get(data["path"], params={"view": "corrections"}).json()["items"] == [correction]
    pending = api.get("/api/annotations/pending").json()["items"]
    assert [r["id"] for r in pending] == [row["id"], correction["id"]]
    assert not api.get("/api/annotations/export").text
    confirm(api, correction, "train")
    confirm(api, row, "train")
    exported = [json.loads(line) for line in api.get("/api/annotations/export").text.splitlines()]
    assert len(exported) == 2
    assert exported[-1]["is_license"] is False and exported[-1]["subtype"] == row["subtype"]
    for flag, code in [
        (True, "invoice_new"),
        (False, "renew"),
        (1, "reset"),
        (None, "trial"),
        (False, "custom"),
    ]:
        response = api.post(
            data["path"],
            json={
                "stage": "classification",
                "field": "business_label",
                "is_license": flag,
                "value": code,
            },
        )
        assert response.status_code == 422


def test_template_agreement_dispute_review_and_revoke(api: TestClient, data: dict) -> None:
    def threads(status: str) -> list[int]:
        result = api.get("/api/annotations/threads", params={"q": "Quote", "status": status})
        assert result.is_success, result.text
        return [row["id"] for row in result.json()["items"]]

    assert data["thread"] in threads("unlabeled")
    first = label(api, data, True, "unclassified")
    confirm(api, first, "train")
    assert data["thread"] in threads("labeled")
    login(api, SECOND)
    same = label(api, data, True, "unclassified")
    assert same["review_status"] == "labeled" and not same["is_final"]
    assert len(api.get("/api/annotations/export").text.splitlines()) == 1
    different = label(api, data, False, "unclassified")
    assert data["thread"] in threads("disputed")
    assert different["supersedes_id"] == same["id"]
    rows = api.get(data["path"]).json()["items"]
    assert [(r["status"], r["is_license"]) for r in rows] == [
        ("active", False),
        ("superseded", True),
        ("active", True),
    ]
    assert rows[0]["created_by_name"] == "Other"
    assert all(r["review_status"] == "disputed" and not r["is_final"] for r in rows)
    assert not api.get("/api/annotations/export").text
    assert api.post(f"/api/annotations/{first['id']}/revoke").status_code == 403
    path = f"/api/annotations/{first['id']}/adjudicate"
    reviewed = api.post(path).json()
    assert data["thread"] in threads("reviewed")
    assert reviewed["is_final"] and reviewed["review_status"] == "reviewed"
    assert reviewed["reviewed_by_id"] == different["created_by_id"]
    assert api.post(path).status_code == 409
    revoke(api, different)
    login(api, ADMIN)
    assert api.get(data["path"]).json()["items"][-1]["is_final"]
    assert revoke(api, first)["review_status"] == "unlabeled"


def test_disputed_correction_has_no_lock_or_confirmation(api: TestClient, data: dict) -> None:
    first = annotate(api, data, "category", "demo")
    login(api, SECOND)
    second = annotate(api, data, "category", "inquiry")
    assert second["review_status"] == "disputed"
    current = detail(api, data)
    assert (current["category"], current["confidence"]) == ("quote_new", 0.9)
    assert not current["classification"]["locked_fields"]
    assert not api.get("/api/annotations/pending").json()["items"]
    assert api.post(f"/api/annotations/{first['id']}/confirm").status_code == 409
    assert api.post(f"/api/annotations/{second['id']}/adjudicate").is_success
    assert detail(api, data)["category"] == "inquiry"
    revoke(api, second)
    assert detail(api, data)["category"] == "demo"
    assert detail(api, data)["classification"]["locked_fields"] == ["category"]
    login(api, ADMIN)
    revoke(api, first)
    assert detail(api, data)["category"] == "quote_new"


def test_reviewer_can_change_their_vote_to_match_another_correction(
    api: TestClient, data: dict
) -> None:
    first = annotate(api, data, "category", "demo")
    login(api, SECOND)
    second = annotate(api, data, "category", "inquiry")
    api.post(f"/api/annotations/{first['id']}/adjudicate").raise_for_status()
    agreed = annotate(api, data, "category", "demo", action="accept")
    assert agreed["supersedes_id"] == second["id"]
    assert agreed["review_status"] == "labeled"
    assert detail(api, data)["confidence"] is None
    assert len(api.get("/api/annotations/pending").json()["items"]) == 1
    login(api, ADMIN)
    revoke(api, first)
    assert detail(api, data)["category"] == "demo"
    assert detail(api, data)["confidence"] is None


def test_merge_keeps_independent_votes_and_message_decisions(
    api: TestClient, data: dict, db_session: Session
) -> None:
    other = {"thread": thread_of(db_session, "<d@x>")}
    message = db_session.scalar(select(Message).where(Message.rfc_message_id == "<d@x>"))
    first = annotate(api, other, "cleaned_body", "Text A", message_id=message.id)
    annotate(api, data, "summary_en", "First")
    login(api, SECOND)
    second = annotate(api, other, "cleaned_body", "Text B", message_id=message.id)
    assert second["review_status"] == "disputed"
    annotate(api, other, "summary_en", "Other")
    prepare(
        db_session, reply("<bridge@x>", at(4, 9), "<q@x>", "<d@x>", body_text="Joining threads")
    )
    rows = api.get(data["path"]).json()["items"]
    assert len(rows) == 4 and all(r["review_status"] == "disputed" for r in rows)
    revoke(api, second)
    assert api.get(data["path"]).json()["items"][-1]["id"] == first["id"]
    db_session.refresh(message)
    assert message.cleaned_body == "Text A"


def test_merge_keeps_review_when_no_new_choices_are_added(
    api: TestClient, data: dict, db_session: Session
) -> None:
    other = {"path": f"/api/threads/{thread_of(db_session, '<d@x>')}/annotations"}
    first = label(api, other, True, "renew")
    login(api, SECOND)
    label(api, other, False, "invoice_extend")
    reviewed = api.post(f"/api/annotations/{first['id']}/adjudicate").json()
    prepare(
        db_session, reply("<bridge@x>", at(4, 9), "<q@x>", "<d@x>", body_text="Joining threads")
    )
    rows = api.get(data["path"], params={"view": "labels"}).json()["items"]
    assert len(rows) == 2
    (winner,) = [r for r in rows if r["is_final"]]
    assert winner["id"] == first["id"]
    assert winner["review_status"] == "reviewed"
    assert winner["reviewed_at"] == reviewed["reviewed_at"]
    assert winner["reviewed_by_id"] == reviewed["reviewed_by_id"]


def test_migrate_confirmed_legacy_correction(
    api: TestClient, data: dict, db_session: Session
) -> None:
    first = annotate(api, data, "category", "demo")
    assert api.post(f"/api/annotations/{first['id']}/confirm", json={"purpose": "train"}).is_success
    config = alembic_config(db_session.connection())
    command.downgrade(config, "5e343d6a7f18")
    command.upgrade(config, "head")
    db_session.expire_all()
    row = api.get(data["path"]).json()["items"][0]
    assert row["id"] == first["id"] and row["created_by_id"] == first["created_by_id"]
    assert row["is_final"] and row["confirmation_status"] == "confirmed"
    assert detail(api, data)["classification"]["locked_fields"] == ["category"]
    sheet = label(api, data, True, "reset")
    revoke(api, sheet)
    assert api.get(data["path"], params={"view": "corrections"}).json()["items"] == [row]
    revoke(api, row)
    assert detail(api, data)["category"] == "quote_new"
