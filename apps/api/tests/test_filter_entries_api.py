from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.main import create_app
from app.models import FilterEntry
from app.models.enums import FilterAction, FilterTarget, UserRole
from tests.api_utils import sign_in
from tests.db_utils import resolve_test_database_url

SETTINGS = Settings(
    _env_file=None,
    database_url=resolve_test_database_url(),
    allowed_senders=["partner@vendor.example"],
    blocked_domains=["ads.example"],
    blocked_keywords=["Flash Sale"],
)


@pytest.fixture
def app() -> FastAPI:
    return create_app(SETTINGS)


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.VIEWER)
    return api


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def store(session: Session, action: str, target: str, value: str) -> FilterEntry:
    entry = FilterEntry(action=FilterAction(action), target=FilterTarget(target), value=value)
    session.add(entry)
    session.flush()
    return entry


def stored(session: Session) -> list[tuple[str, str, str]]:
    session.expire_all()
    return [
        (e.action.value, e.target.value, e.value)
        for e in session.scalars(select(FilterEntry).order_by(FilterEntry.id))
    ]


def errors(response: Any) -> list[dict[str, str]]:
    assert response.status_code == 422, response.text
    return response.json()["error"]["details"]


def add(api: TestClient, action: str, target: str, value: str) -> Any:
    return api.post(
        "/api/settings/filters", json={"action": action, "target": target, "value": value}
    )


class TestList:
    def test_environment_entries_first_within_each_kind(
        self, admin: TestClient, db_session: Session
    ) -> None:
        store(db_session, "block", "keyword", "Clearance")
        store(db_session, "allow", "domain", "friends.example")
        store(db_session, "allow", "sender", "news@friends.example")

        items = admin.get("/api/settings/filters").json()

        assert [(i["action"], i["target"], i["value"], i["source"]) for i in items] == [
            ("allow", "sender", "partner@vendor.example", "environment"),
            ("allow", "sender", "news@friends.example", "console"),
            ("allow", "domain", "friends.example", "console"),
            ("block", "domain", "ads.example", "environment"),
            ("block", "keyword", "Flash Sale", "environment"),
            ("block", "keyword", "Clearance", "console"),
        ]
        assert items[0]["id"] is None and items[0]["created_at"] is None
        assert items[1]["id"] is not None and items[1]["created_at"] is not None

    def test_filtered_by_action_and_target(self, admin: TestClient, db_session: Session) -> None:
        store(db_session, "block", "keyword", "Clearance")

        items = admin.get(
            "/api/settings/filters", params={"action": "block", "target": "keyword"}
        ).json()

        assert [i["value"] for i in items] == ["Flash Sale", "Clearance"]


class TestCreate:
    @pytest.mark.parametrize(
        ("action", "target", "value", "saved"),
        [
            ("allow", "sender", " News@Friends.Example ", "news@friends.example"),
            ("block", "domain", "@Spam.Example", "spam.example"),
            ("block", "keyword", "  Limited Offer ", "Limited Offer"),
        ],
    )
    def test_add_normalized(
        self,
        admin: TestClient,
        db_session: Session,
        action: str,
        target: str,
        value: str,
        saved: str,
    ) -> None:
        response = add(admin, action, target, value)

        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["value"], body["source"]) == (saved, "console")
        assert body["created_by_id"] is not None
        assert stored(db_session) == [(action, target, saved)]

    @pytest.mark.parametrize(
        ("action", "target", "value", "field", "code"),
        [
            ("allow", "keyword", "Sale", "body.target", "keyword_cannot_be_allowed"),
            ("block", "sender", "spammer", "body.value", "invalid_email"),
            ("block", "domain", "not a domain", "body.value", "invalid_domain"),
            ("block", "keyword", "   ", "body.value", "string_too_short"),
            ("deny", "keyword", "Sale", "body.action", "enum"),
        ],
    )
    def test_checks_the_input(
        self,
        admin: TestClient,
        db_session: Session,
        action: str,
        target: str,
        value: str,
        field: str,
        code: str,
    ) -> None:
        assert errors(add(admin, action, target, value)) == [{"field": field, "code": code}]
        assert stored(db_session) == []

    @pytest.mark.parametrize(
        ("action", "target", "value"),
        [
            ("allow", "sender", "Partner@Vendor.example"),
            ("block", "domain", "ads.example"),
            ("block", "keyword", "flash sale"),
            ("block", "keyword", "CLEARANCE"),
            ("block", "domain", "spam.example"),
        ],
    )
    def test_refuses_an_entry_already_listed(
        self, admin: TestClient, db_session: Session, action: str, target: str, value: str
    ) -> None:
        store(db_session, "block", "keyword", "Clearance")
        store(db_session, "block", "domain", "spam.example")

        response = add(admin, action, target, value)

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "entry_exists"}]

    def test_the_same_value_may_be_allowed_and_blocked(
        self, admin: TestClient, db_session: Session
    ) -> None:
        assert add(admin, "allow", "domain", "ads.example").status_code == 201


class TestUpdate:
    def test_change_value(self, admin: TestClient, db_session: Session) -> None:
        entry = store(db_session, "block", "domain", "spam.example")

        response = admin.patch(f"/api/settings/filters/{entry.id}", json={"value": "SPAM.example"})

        assert response.status_code == 200, response.text
        assert response.json()["value"] == "spam.example"
        assert stored(db_session) == [("block", "domain", "spam.example")]

    def test_checks_against_the_entry_target(self, admin: TestClient, db_session: Session) -> None:
        entry = store(db_session, "block", "sender", "spam@spam.example")

        response = admin.patch(f"/api/settings/filters/{entry.id}", json={"value": "spam.example"})

        assert errors(response) == [{"field": "body.value", "code": "invalid_email"}]

    def test_refuses_another_entrys_value(self, admin: TestClient, db_session: Session) -> None:
        entry = store(db_session, "block", "keyword", "Clearance")
        store(db_session, "block", "keyword", "Last chance")

        response = admin.patch(f"/api/settings/filters/{entry.id}", json={"value": "last CHANCE"})

        assert response.status_code == 409

    def test_only_the_value_changes(self, admin: TestClient, db_session: Session) -> None:
        entry = store(db_session, "block", "keyword", "Clearance")

        response = admin.patch(
            f"/api/settings/filters/{entry.id}", json={"value": "Sale", "action": "allow"}
        )

        assert errors(response) == [{"field": "body.action", "code": "extra_forbidden"}]

    def test_unknown_entry(self, admin: TestClient) -> None:
        assert admin.patch("/api/settings/filters/999999", json={"value": "x"}).status_code == 404


class TestDelete:
    def test_delete(self, admin: TestClient, db_session: Session) -> None:
        entry = store(db_session, "allow", "domain", "friends.example")

        assert admin.delete(f"/api/settings/filters/{entry.id}").status_code == 204
        assert stored(db_session) == []

    def test_unknown_entry(self, admin: TestClient) -> None:
        assert admin.delete("/api/settings/filters/999999").status_code == 404


def test_viewers_cannot_change(viewer: TestClient, db_session: Session) -> None:
    entry = store(db_session, "allow", "domain", "friends.example")

    assert viewer.get("/api/settings/filters").status_code == 403
    assert add(viewer, "block", "domain", "spam.example").status_code == 403
    assert (
        viewer.patch(f"/api/settings/filters/{entry.id}", json={"value": "x.example"}).status_code
        == 403
    )
    assert viewer.delete(f"/api/settings/filters/{entry.id}").status_code == 403
    assert stored(db_session) == [("allow", "domain", "friends.example")]


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/settings/filters").status_code == 401
