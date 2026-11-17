"""Admins maintain customers without changing the active classification configuration."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, Customer, CustomerDomain, CustomerEmail
from app.models.enums import UserRole
from tests.api_utils import sign_in

CONTOSO = {
    "name": "Contoso",
    "key_customer": True,
    "domains": ["contoso.example", "Contoso.cn"],
    "emails": ["Ada@gmail.com", "ada@gmail.com"],
}


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def details(response: Any) -> list[dict[str, str]]:
    assert response.status_code == 422, response.text
    return response.json()["error"]["details"]


def conflict(response: Any) -> str:
    assert response.status_code == 409, response.text
    return response.json()["error"]["details"][0]["code"]


def test_an_admin_saves_a_customer_with_domains_and_a_free_mailbox(
    admin: TestClient, db_session: Session
) -> None:
    before = ok(admin.get("/api/configs"))
    created = ok(admin.post("/api/customers", json=CONTOSO), 201)

    assert created["name"] == "Contoso"
    assert created["key_customer"] is True
    assert created["domains"] == ["contoso.cn", "contoso.example"]
    assert created["emails"] == ["ada@gmail.com"]
    assert ok(admin.get("/api/customers")) == [created]
    assert ok(admin.get(f"/api/customers/{created['id']}")) == created

    after = ok(admin.get("/api/configs"))
    assert after["active"]["content_hash"] == before["active"]["content_hash"]
    assert after["candidate"] == before["candidate"]
    db_session.expire_all()
    event = db_session.scalar(select(AuditEvent).where(AuditEvent.action == "customer_created"))
    assert event is not None
    assert event.after == {
        "name": "Contoso",
        "key_customer": True,
        "domains": ["contoso.cn", "contoso.example"],
        "emails": ["ada@gmail.com"],
    }


def test_company_domains_and_free_mail_domains_are_refused(admin: TestClient) -> None:
    ok(
        admin.patch(
            "/api/settings/general",
            json={"company_domains": ["doublebridge.example", "mail.acme.example"]},
        )
    )

    company = admin.post("/api/customers", json={"name": "Us", "domains": ["doublebridge.example"]})
    assert details(company) == [{"field": "body.domains.0", "code": "company_domain"}]
    parent = admin.post("/api/customers", json={"name": "Us", "domains": ["acme.example"]})
    assert details(parent) == [{"field": "body.domains.0", "code": "company_domain"}]
    free = admin.post(
        "/api/customers",
        json={
            "name": "Shared",
            "domains": ["gmail.com", "mail.outlook.com"],
            "emails": ["a@doublebridge.example", "b@sub.mail.acme.example"],
        },
    )
    assert details(free) == [
        {"field": "body.domains.0", "code": "free_mail_domain"},
        {"field": "body.domains.1", "code": "free_mail_domain"},
        {"field": "body.emails.0", "code": "company_email"},
        {"field": "body.emails.1", "code": "company_email"},
    ]


def test_the_same_name_domain_or_mailbox_cannot_belong_to_two_customers(admin: TestClient) -> None:
    ok(admin.post("/api/customers", json=CONTOSO), 201)
    assert conflict(admin.post("/api/customers", json={"name": "contoso"})) == "name_taken"
    taken = admin.post("/api/customers", json={"name": "Other", "domains": ["contoso.example"]})
    assert conflict(taken) == "domain_taken"
    assert (
        conflict(admin.post("/api/customers", json={"name": "Other", "emails": ["ada@gmail.com"]}))
        == "email_taken"
    )
    # A mailbox may name one customer even when another customer owns the domain.
    special = ok(
        admin.post(
            "/api/customers",
            json={"name": "Ada", "emails": ["ada@contoso.example"]},
        ),
        201,
    )
    assert special["emails"] == ["ada@contoso.example"]
    nested = ok(
        admin.post("/api/customers", json={"name": "Mail", "domains": ["mail.contoso.example"]}),
        201,
    )
    assert nested["domains"] == ["mail.contoso.example"]


def test_editing_replaces_rules_and_delete_frees_them(
    admin: TestClient, db_session: Session
) -> None:
    created = ok(admin.post("/api/customers", json=CONTOSO), 201)
    same = ok(admin.patch(f"/api/customers/{created['id']}", json={}))
    assert same["name"] == "Contoso"

    updated = ok(
        admin.patch(
            f"/api/customers/{created['id']}",
            json={"name": "Contoso AG", "key_customer": False, "domains": [], "emails": []},
        )
    )
    assert updated["name"] == "Contoso AG"
    assert updated["key_customer"] is False
    assert updated["domains"] == [] and updated["emails"] == []
    db_session.expire_all()
    assert db_session.scalars(select(CustomerDomain)).all() == []
    assert db_session.scalars(select(CustomerEmail)).all() == []

    assert admin.delete(f"/api/customers/{created['id']}").status_code == 204
    assert admin.get(f"/api/customers/{created['id']}").status_code == 404
    db_session.expire_all()
    assert db_session.get(Customer, created["id"]) is None
    again = ok(admin.post("/api/customers", json={"name": "Contoso"}), 201)
    assert again["id"] != created["id"]


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"name": "  "}, "body.name", "string_too_short"),
        ({"name": "Contoso", "domains": ["not a domain"]}, "body.domains.0", "invalid_domain"),
        ({"name": "Contoso", "emails": ["ada"]}, "body.emails.0", "invalid_email"),
        ({"name": "Contoso", "rank": 1}, "body.rank", "extra_forbidden"),
    ],
)
def test_invalid_customer_values(
    admin: TestClient, body: dict[str, Any], field: str, code: str
) -> None:
    assert details(admin.post("/api/customers", json=body)) == [{"field": field, "code": code}]


def test_null_does_not_clear_a_rule(admin: TestClient) -> None:
    created = ok(
        admin.post("/api/customers", json={"name": "Contoso", "domains": ["a.example"]}), 201
    )
    response = admin.patch(f"/api/customers/{created['id']}", json={"domains": None})
    assert details(response) == [{"field": "body.domains", "code": "null_not_allowed"}]


def test_a_viewer_can_read_but_not_change(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    created = ok(api.post("/api/customers", json={"name": "Contoso"}), 201)
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.VIEWER)

    assert ok(api.get("/api/customers"))[0]["id"] == created["id"]
    assert api.post("/api/customers", json={"name": "Other"}).status_code == 403
    assert api.patch(f"/api/customers/{created['id']}", json={"name": "Other"}).status_code == 403
    assert api.delete(f"/api/customers/{created['id']}").status_code == 403


def test_a_signed_out_caller_is_rejected(api: TestClient) -> None:
    assert api.get("/api/customers").status_code == 401
    assert api.post("/api/customers", json={"name": "Contoso"}).status_code == 401
