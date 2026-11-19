from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Category, Customer, MailGroup, RecipientRule
from app.models.enums import DigestPeriod, UserRole
from tests.api_utils import SALES, sign_in
from tests.test_digest_issue import ALICE, BOB, issue, rule


@pytest.fixture
def sales(db_session: Session) -> MailGroup:
    group = MailGroup(address=SALES, name="Sales")
    db_session.add(group)
    db_session.flush()
    return group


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


def fetch(session: Session, rule_id: int) -> RecipientRule | None:
    session.expire_all()
    return session.get(RecipientRule, rule_id)


class TestList:
    def test_rules_with_their_scope(
        self, admin: TestClient, db_session: Session, sales: MailGroup
    ) -> None:
        demo = db_session.scalar(select(Category).where(Category.code == "demo"))
        assert demo is not None
        rule(db_session, name="Weekly all", period=DigestPeriod.WEEKLY, enabled=False)
        rule(db_session, name="Sales demos", mail_group_id=sales.id, category_id=demo.id)

        items = admin.get("/api/settings/recipient-rules").json()

        assert [(r["name"], r["period"], r["enabled"]) for r in items] == [
            ("Sales demos", "daily", True),
            ("Weekly all", "weekly", False),
        ]
        first = items[0]
        assert first["group"] == {"id": sales.id, "address": SALES, "name": "Sales"}
        assert first["category"] == "demo"
        assert first["recipients"] == [ALICE, BOB]
        assert (first["language"], first["skip_if_empty"]) == ("en", False)
        assert (items[1]["group"], items[1]["category"]) == (None, None)


class TestCreate:
    def test_add(self, admin: TestClient, db_session: Session, sales: MailGroup) -> None:
        response = admin.post(
            "/api/settings/recipient-rules",
            json={
                "name": " Sales quotes ",
                "period": "daily",
                "group_id": sales.id,
                "category": "quote_new",
                "recipients": [" Alice@Example.com", "bob@example.com", "alice@example.com"],
                "language": "zh-CN",
                "skip_if_empty": True,
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["name"] == "Sales quotes"
        assert body["group"]["id"] == sales.id
        assert body["category"] == "quote_new"
        assert body["recipients"] == [ALICE, BOB]
        assert (body["language"], body["skip_if_empty"], body["enabled"]) == ("zh-CN", True, True)
        stored = fetch(db_session, body["id"])
        assert stored is not None and [group.id for group in stored.groups] == [sales.id]
        assert [category.code for category in stored.categories] == ["quote_new"]

    def test_scope_defaults_to_everything(self, admin: TestClient) -> None:
        body = admin.post(
            "/api/settings/recipient-rules",
            json={"name": "All", "period": "weekly", "recipients": [ALICE]},
        ).json()

        assert (body["group"], body["category"], body["language"]) == (None, None, "en")

    @pytest.mark.parametrize(
        ("fields", "field", "code"),
        [
            ({"recipients": []}, "body.recipients", "too_short"),
            ({"recipients": ["alice"]}, "body.recipients.0", "invalid_email"),
            ({"group_id": 999999}, "body.group_id", "not_found"),
            ({"category": "nope"}, "body.category", "not_found"),
            ({"period": "monthly"}, "body.period", "enum"),
            ({"language": "fr"}, "body.language", "enum"),
            ({"name": ""}, "body.name", "string_too_short"),
            ({"mail_group_id": 1}, "body.mail_group_id", "extra_forbidden"),
        ],
    )
    def test_checks_the_input(
        self,
        admin: TestClient,
        db_session: Session,
        fields: dict[str, Any],
        field: str,
        code: str,
    ) -> None:
        body = {"name": "All", "period": "daily", "recipients": [ALICE]} | fields

        response = admin.post("/api/settings/recipient-rules", json=body)

        assert errors(response) == [{"field": field, "code": code}]
        assert db_session.scalar(select(RecipientRule)) is None


class TestUpdate:
    def test_change(self, admin: TestClient, db_session: Session, sales: MailGroup) -> None:
        found = rule(db_session, mail_group_id=sales.id)

        response = admin.patch(
            f"/api/settings/recipient-rules/{found.id}",
            json={"group_id": None, "category": "demo", "recipients": [BOB], "enabled": False},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["group"], body["category"], body["recipients"]) == (None, "demo", [BOB])
        assert body["name"] == "Sales daily"
        assert body["enabled"] is False

    def test_fields_left_out_stay(
        self, admin: TestClient, db_session: Session, sales: MailGroup
    ) -> None:
        found = rule(db_session, mail_group_id=sales.id)

        body = admin.patch(
            f"/api/settings/recipient-rules/{found.id}", json={"period": "weekly"}
        ).json()

        assert (body["period"], body["group"]["id"]) == ("weekly", sales.id)
        assert body["recipients"] == [ALICE, BOB]

    @pytest.mark.parametrize(
        "field", ["name", "period", "recipients", "language", "skip_if_empty", "enabled"]
    )
    def test_required_fields_cannot_be_cleared(
        self, admin: TestClient, db_session: Session, field: str
    ) -> None:
        found = rule(db_session)

        response = admin.patch(f"/api/settings/recipient-rules/{found.id}", json={field: None})

        assert errors(response) == [{"field": f"body.{field}", "code": "null_not_allowed"}]

    def test_unknown_group(self, admin: TestClient, db_session: Session) -> None:
        found = rule(db_session)

        response = admin.patch(
            f"/api/settings/recipient-rules/{found.id}", json={"group_id": 999999}
        )

        assert errors(response) == [{"field": "body.group_id", "code": "not_found"}]

    def test_unknown_rule(self, admin: TestClient) -> None:
        response = admin.patch("/api/settings/recipient-rules/999999", json={"name": "X"})

        assert response.status_code == 404


class TestDelete:
    def test_a_rule_without_digests(self, admin: TestClient, db_session: Session) -> None:
        found = rule(db_session)

        response = admin.delete(f"/api/settings/recipient-rules/{found.id}")

        assert response.status_code == 204
        assert fetch(db_session, found.id) is None

    def test_a_rule_with_digests_is_kept(self, admin: TestClient, db_session: Session) -> None:
        found = rule(db_session)
        assert issue(db_session, 2)

        response = admin.delete(f"/api/settings/recipient-rules/{found.id}")

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "rule_has_digests"}]
        assert fetch(db_session, found.id) is not None

    def test_unknown_rule(self, admin: TestClient) -> None:
        assert admin.delete("/api/settings/recipient-rules/999999").status_code == 404


def test_viewers_cannot_change(viewer: TestClient, db_session: Session) -> None:
    found = rule(db_session)

    assert viewer.get("/api/settings/recipient-rules").status_code == 403
    assert viewer.post("/api/settings/recipient-rules", json={}).status_code == 403
    assert viewer.patch(f"/api/settings/recipient-rules/{found.id}", json={}).status_code == 403
    assert viewer.delete(f"/api/settings/recipient-rules/{found.id}").status_code == 403
    assert fetch(db_session, found.id) is not None


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/settings/recipient-rules").status_code == 401


class TestManyChoices:
    def test_lists_every_group_category_and_customer(
        self, admin: TestClient, db_session: Session, sales: MailGroup
    ) -> None:
        support = MailGroup(address="support@example.com", name="Support")
        contoso = Customer(name="Contoso", name_key="contoso")
        db_session.add_all([support, contoso])
        db_session.flush()

        response = admin.post(
            "/api/settings/recipient-rules",
            json={
                "name": "Desk",
                "period": "daily",
                "group_ids": [sales.id, support.id, sales.id],
                "categories": ["quote_new", "demo", "quote_new"],
                "customer_ids": [contoso.id],
                "include_unassigned": True,
                "recipients": [ALICE],
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["group"] is None and body["category"] is None
        assert [group["address"] for group in body["groups"]] == [SALES, support.address]
        assert {row["code"] for row in body["categories"]} == {"demo", "quote_new"}
        assert all(row["archived"] is False for row in body["categories"])
        assert body["customers"] == [{"id": contoso.id, "name": "Contoso"}]
        assert body["include_unassigned"] is True

    def test_empty_lists_leave_the_side_open(self, admin: TestClient) -> None:
        body = admin.post(
            "/api/settings/recipient-rules",
            json={
                "name": "All",
                "period": "daily",
                "group_ids": [],
                "categories": [],
                "customer_ids": [],
                "recipients": [ALICE],
            },
        ).json()

        assert (body["groups"], body["categories"], body["customers"]) == ([], [], [])
        assert body["include_unassigned"] is False
        assert (body["group"], body["category"]) == (None, None)

    def test_clearing_groups_on_update(
        self, admin: TestClient, db_session: Session, sales: MailGroup
    ) -> None:
        found = rule(db_session, mail_group_id=sales.id)

        body = admin.patch(
            f"/api/settings/recipient-rules/{found.id}", json={"group_ids": []}
        ).json()

        assert body["groups"] == [] and body["group"] is None

    @pytest.mark.parametrize(
        ("fields", "field", "code"),
        [
            ({"group_ids": [999999]}, "body.group_ids", "not_found"),
            ({"categories": ["nope"]}, "body.categories", "not_found"),
            ({"customer_ids": [999999]}, "body.customer_ids", "not_found"),
            (
                {"group_id": 1, "group_ids": [1]},
                "body.group_ids",
                "scope_field_conflict",
            ),
            (
                {"category": "demo", "categories": ["demo"]},
                "body.categories",
                "scope_field_conflict",
            ),
        ],
    )
    def test_rejects_unknown_choices_and_both_forms(
        self, admin: TestClient, fields: dict[str, Any], field: str, code: str
    ) -> None:
        response = admin.post(
            "/api/settings/recipient-rules",
            json={"name": "All", "period": "daily", "recipients": [ALICE]} | fields,
        )

        assert errors(response) == [{"field": field, "code": code}]

    def test_a_new_rule_cannot_name_an_archived_category(
        self, admin: TestClient, db_session: Session
    ) -> None:
        demo = db_session.scalars(select(Category).where(Category.code == "demo")).one()
        demo.archived_at = datetime.now(UTC)
        db_session.flush()

        response = admin.post(
            "/api/settings/recipient-rules",
            json={"name": "Demos", "period": "daily", "category": "demo", "recipients": [ALICE]},
        )

        assert errors(response) == [{"field": "body.category", "code": "category_inactive"}]

    def test_archiving_keeps_the_rule_and_marks_the_category(
        self, admin: TestClient, db_session: Session
    ) -> None:
        demo = db_session.scalars(select(Category).where(Category.code == "demo")).one()
        quote = db_session.scalars(select(Category).where(Category.code == "quote_new")).one()
        created = admin.post(
            "/api/settings/recipient-rules",
            json={
                "name": "Demos",
                "period": "daily",
                "categories": ["demo"],
                "recipients": [ALICE],
            },
        ).json()
        demo.archived_at = datetime.now(UTC)
        quote.archived_at = datetime.now(UTC)
        db_session.flush()

        listed = admin.get("/api/settings/recipient-rules").json()
        assert listed[0]["category"] == "demo"
        assert listed[0]["categories"] == [{"code": "demo", "archived": True}]

        kept = admin.patch(
            f"/api/settings/recipient-rules/{created['id']}", json={"category": "demo"}
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["categories"] == [{"code": "demo", "archived": True}]

        added = admin.patch(
            f"/api/settings/recipient-rules/{created['id']}",
            json={"categories": ["demo", "quote_new"]},
        )
        assert errors(added) == [{"field": "body.categories", "code": "category_inactive"}]
        db_session.expire_all()
        stored = fetch(db_session, created["id"])
        assert stored is not None and [row.code for row in stored.categories] == ["demo"]

    def test_a_customer_named_by_a_rule_cannot_be_deleted(
        self, admin: TestClient, db_session: Session
    ) -> None:
        contoso = Customer(name="Contoso", name_key="contoso")
        db_session.add(contoso)
        db_session.flush()
        rule(db_session, customers=[contoso])

        response = admin.delete(f"/api/customers/{contoso.id}")

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "customer_has_rules"}]
        assert db_session.get(Customer, contoso.id) is not None
