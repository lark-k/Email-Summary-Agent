from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.main import create_app
from app.models import AppSetting, Category, Classification, MailGroup
from app.models.enums import Priority, UserRole
from tests.api_utils import SALES, SUPPORT, seed_threads, sign_in, thread_of
from tests.db_utils import resolve_test_database_url

SETTINGS = Settings(
    _env_file=None,
    database_url=resolve_test_database_url(),
    company_domains=["example.com"],
)
DEFAULTS = {
    "company_domains": ["example.com"],
    "digest_send_time": "08:00:00",
    "body_retention_days": 90,
    "example_retention_days": 90,
    "eval_retention_days": 180,
    "log_retention_days": 365,
    "audit_retention_days": 730,
}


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


def errors(response: Any) -> list[dict[str, str]]:
    assert response.status_code == 422, response.text
    return response.json()["error"]["details"]


class TestGeneral:
    def test_environment_values_while_nothing_is_saved(self, admin: TestClient) -> None:
        response = admin.get("/api/settings/general")

        assert response.status_code == 200
        assert response.json() == DEFAULTS | {
            "timezone": "Asia/Shanghai",
            "saved": [],
            "defaults": DEFAULTS,
        }

    def test_admins_save_values(self, admin: TestClient, db_session: Session) -> None:
        response = admin.patch(
            "/api/settings/general",
            json={
                "company_domains": [" @Corp.Example ", "corp.example", "mail.corp.example"],
                "digest_send_time": "07:30:45",
                "log_retention_days": 30,
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["company_domains"] == ["corp.example", "mail.corp.example"]
        assert body["digest_send_time"] == "07:30:00"
        assert body["log_retention_days"] == 30
        assert body["body_retention_days"] == 90
        assert body["saved"] == ["company_domains", "digest_send_time", "log_retention_days"]
        assert body["defaults"] == DEFAULTS
        row = db_session.get(AppSetting, 1, populate_existing=True)
        assert row is not None and row.updated_by_id is not None

    def test_fields_left_out_stay(self, admin: TestClient) -> None:
        admin.patch("/api/settings/general", json={"digest_send_time": "07:30"})

        body = admin.patch("/api/settings/general", json={"body_retention_days": 60}).json()

        assert (body["digest_send_time"], body["body_retention_days"]) == ("07:30:00", 60)
        assert body["saved"] == ["body_retention_days", "digest_send_time"]

    def test_null_goes_back_to_the_environment(self, admin: TestClient) -> None:
        admin.patch("/api/settings/general", json={"digest_send_time": "07:30"})

        body = admin.patch("/api/settings/general", json={"digest_send_time": None}).json()

        assert body["digest_send_time"] == "08:00:00"
        assert body["saved"] == []

    def test_no_company_domains_can_be_saved(self, admin: TestClient) -> None:
        body = admin.patch("/api/settings/general", json={"company_domains": []}).json()

        assert body["company_domains"] == []
        assert body["saved"] == ["company_domains"]

    @pytest.mark.parametrize(
        ("body", "field", "code"),
        [
            ({"company_domains": ["not a domain"]}, "body.company_domains.0", "invalid_domain"),
            ({"company_domains": ["a@corp.example"]}, "body.company_domains.0", "invalid_domain"),
            ({"company_domains": "corp.example"}, "body.company_domains", "list_type"),
            ({"digest_send_time": "08:00+08:00"}, "body.digest_send_time", "time_has_offset"),
            ({"digest_send_time": "25:00"}, "body.digest_send_time", "time_parsing"),
            ({"body_retention_days": 0}, "body.body_retention_days", "greater_than_equal"),
            ({"audit_retention_days": 3651}, "body.audit_retention_days", "less_than_equal"),
            ({"timezone": "UTC"}, "body.timezone", "extra_forbidden"),
        ],
    )
    def test_invalid_values(
        self, admin: TestClient, db_session: Session, body: dict[str, Any], field: str, code: str
    ) -> None:
        response = admin.patch("/api/settings/general", json=body)

        assert errors(response) == [{"field": field, "code": code}]
        assert db_session.get(AppSetting, 1) is None

    def test_viewers_cannot_change(self, viewer: TestClient, db_session: Session) -> None:
        response = viewer.patch("/api/settings/general", json={"log_retention_days": 30})

        assert response.status_code == 403
        assert viewer.get("/api/settings/general").status_code == 403
        assert db_session.get(AppSetting, 1) is None


class TestGroups:
    @pytest.fixture(autouse=True)
    def groups(self, db_session: Session) -> None:
        db_session.add_all(
            [
                MailGroup(address=SUPPORT, name="Support", list_id="support.example.com"),
                MailGroup(address=SALES, name="Sales", enabled=False),
            ]
        )
        db_session.flush()

    def group_id(self, session: Session, address: str) -> int:
        found = session.scalar(select(MailGroup.id).where(MailGroup.address == address))
        assert found is not None
        return found

    def test_list_includes_disabled_groups(self, viewer: TestClient) -> None:
        items = viewer.get("/api/settings/groups").json()

        assert [(g["address"], g["list_id"], g["enabled"]) for g in items] == [
            (SALES, None, False),
            (SUPPORT, "support.example.com", True),
        ]

    def test_add(self, admin: TestClient, db_session: Session) -> None:
        response = admin.post(
            "/api/settings/groups",
            json={
                "address": " Billing@Example.com ",
                "list_id": "Billing <Billing.Example.com>",
                "name": " Billing ",
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["address"], body["list_id"], body["name"], body["enabled"]) == (
            "billing@example.com",
            "billing.example.com",
            "Billing",
            True,
        )
        assert db_session.get(MailGroup, body["id"]) is not None

    @pytest.mark.parametrize(
        ("body", "code"),
        [
            ({"address": "SALES@example.com", "name": "Again"}, "address_taken"),
            (
                {"address": "new@example.com", "list_id": "support.example.com", "name": "New"},
                "list_id_taken",
            ),
        ],
    )
    def test_add_refuses_a_registered_address_or_list_id(
        self, admin: TestClient, body: dict[str, Any], code: str
    ) -> None:
        response = admin.post("/api/settings/groups", json=body)

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": code}]

    @pytest.mark.parametrize(
        ("body", "field", "code"),
        [
            ({"address": "billing", "name": "Billing"}, "body.address", "invalid_email"),
            ({"address": "billing@example.com", "name": " "}, "body.name", "string_too_short"),
            ({"address": "billing@example.com"}, "body.name", "missing"),
        ],
    )
    def test_add_checks_the_input(
        self, admin: TestClient, body: dict[str, Any], field: str, code: str
    ) -> None:
        assert errors(admin.post("/api/settings/groups", json=body)) == [
            {"field": field, "code": code}
        ]

    def test_change(self, admin: TestClient, db_session: Session) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        response = admin.patch(
            f"/api/settings/groups/{group_id}",
            json={"name": "Customer support", "enabled": False, "list_id": None},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["address"], body["name"], body["enabled"], body["list_id"]) == (
            SUPPORT,
            "Customer support",
            False,
            None,
        )

    def test_change_keeps_fields_left_out(self, admin: TestClient, db_session: Session) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        body = admin.patch(f"/api/settings/groups/{group_id}", json={"enabled": False}).json()

        assert (body["name"], body["list_id"]) == ("Support", "support.example.com")

    def test_change_refuses_another_groups_address(
        self, admin: TestClient, db_session: Session
    ) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        response = admin.patch(f"/api/settings/groups/{group_id}", json={"address": SALES})

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "address_taken"}]

    def test_own_address_and_list_id_are_not_taken(
        self, admin: TestClient, db_session: Session
    ) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        response = admin.patch(
            f"/api/settings/groups/{group_id}",
            json={"address": SUPPORT, "list_id": "support.example.com"},
        )

        assert response.status_code == 200

    @pytest.mark.parametrize("field", ["address", "name", "enabled"])
    def test_required_fields_cannot_be_cleared(
        self, admin: TestClient, db_session: Session, field: str
    ) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        response = admin.patch(f"/api/settings/groups/{group_id}", json={field: None})

        assert errors(response) == [{"field": f"body.{field}", "code": "null_not_allowed"}]

    def test_unknown_group(self, admin: TestClient) -> None:
        assert admin.patch("/api/settings/groups/999999", json={"name": "X"}).status_code == 404

    def test_viewers_cannot_change(self, viewer: TestClient, db_session: Session) -> None:
        group_id = self.group_id(db_session, SUPPORT)

        assert viewer.post("/api/settings/groups", json={}).status_code == 403
        assert viewer.patch(f"/api/settings/groups/{group_id}", json={}).status_code == 403


class TestPriorities:
    def test_every_category_in_display_order(self, admin: TestClient, db_session: Session) -> None:
        seed_threads(db_session)

        items = admin.get("/api/settings/priorities").json()

        categories = db_session.scalars(select(Category).order_by(Category.sort_order)).all()
        assert [i["category"] for i in items] == [c.code for c in categories]
        by_code = {i["category"]: i for i in items}
        assert by_code["quote_new"]["priority"] == Priority.HIGH.value
        assert by_code["demo"]["priority"] == Priority.LOW.value
        assert by_code["inquiry"] == {
            "category": "inquiry",
            "category_name": by_code["inquiry"]["category_name"],
            "priority": Priority.MEDIUM.value,
        }

    def test_change_is_a_candidate_and_keeps_classified_threads(
        self, admin: TestClient, db_session: Session
    ) -> None:
        seed_threads(db_session)

        response = admin.put("/api/settings/priorities/inquiry", json={"priority": "high"})

        assert response.status_code == 200, response.text
        assert response.json()["priority"] == "high"
        assert response.json()["threads_changed"] == 0
        assert self.priority(db_session, "<i@x>") == Priority.MEDIUM

    def test_manual_overrides_keep_their_priority(
        self, admin: TestClient, db_session: Session
    ) -> None:
        seed_threads(db_session)
        row = db_session.scalars(
            select(Classification).where(Classification.thread_id == thread_of(db_session, "<i@x>"))
        ).one()
        row.priority, row.locked_fields = Priority.LOW, ["priority"]
        db_session.flush()

        response = admin.put("/api/settings/priorities/inquiry", json={"priority": "high"})

        assert response.json()["threads_changed"] == 0
        assert self.priority(db_session, "<i@x>") == Priority.LOW

    def test_unknown_category_or_priority(self, admin: TestClient) -> None:
        assert (
            admin.put("/api/settings/priorities/nope", json={"priority": "high"}).status_code == 404
        )
        assert (
            admin.put("/api/settings/priorities/demo", json={"priority": "top"}).status_code == 422
        )

    def test_viewers_cannot_change(self, viewer: TestClient, db_session: Session) -> None:
        response = viewer.put("/api/settings/priorities/demo", json={"priority": "high"})

        assert response.status_code == 403
        assert viewer.get("/api/settings/priorities").status_code == 403

    def priority(self, session: Session, rfc_message_id: str) -> Priority | None:
        session.expire_all()
        return session.scalar(
            select(Classification.priority).where(
                Classification.thread_id == thread_of(session, rfc_message_id)
            )
        )


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/settings/general").status_code == 401
    assert api.get("/api/settings/groups").status_code == 401
    assert api.get("/api/settings/priorities").status_code == 401
