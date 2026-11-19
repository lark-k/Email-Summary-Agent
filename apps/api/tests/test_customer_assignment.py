"""A thread has one customer, or none. The model name is only a suggestion."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.customers.assign import Rules, assign_customers, decide
from app.models import Category, Classification, Customer, CustomerDomain, CustomerEmail, Thread
from app.models.enums import AssignmentSource, UserRole
from tests.api_utils import sign_in
from tests.test_classify import prepare
from tests.test_threads import at, msg

CONTOSO = Rules({"ada@gmail.com": 1}, (("contoso.example", 1),))


def test_a_mailbox_outranks_a_domain_and_a_free_domain_matches_nobody() -> None:
    ada = decide(["ada@gmail.com", "boss@fabrikam.example"], CONTOSO)
    plain = decide(["boss@contoso.example"], CONTOSO)
    stranger = decide(["bob@gmail.com"], CONTOSO)

    assert (ada.customer_id, ada.source, ada.conflict) == (1, AssignmentSource.EMAIL, False)
    assert (plain.customer_id, plain.source) == (1, AssignmentSource.DOMAIN)
    assert stranger == decide([], CONTOSO)


def test_overlapping_domains_and_two_mailboxes_wait_for_confirmation() -> None:
    rules = Rules(
        {"ada@gmail.com": 1, "bea@gmail.com": 2},
        (("contoso.example", 1), ("mail.contoso.example", 2)),
    )

    overlap = decide(["person@mail.contoso.example"], rules)
    both = decide(["ada@gmail.com", "bea@gmail.com"], rules)

    assert overlap.conflict is True and overlap.customer_id is None
    assert overlap.candidates == (1, 2)
    assert both.conflict is True and both.candidates == (1, 2)


def test_rules_assign_mail_without_using_the_model_name(
    admin: TestClient, db_session: Session
) -> None:
    customer = _customer(db_session, "Contoso", ["contoso.example"], ["ada@gmail.com"])
    category_id = db_session.scalar(select(Category.id).where(Category.code == "quote_new"))
    gmail, stranger, domain = prepare(
        db_session,
        msg("<g@x>", at(2, 9), from_address="ada@gmail.com", subject="Gmail"),
        msg("<s@x>", at(2, 10), from_address="bob@gmail.com", subject="Stranger"),
        msg("<d@x>", at(2, 11), from_address="boss@contoso.example", subject="Domain"),
    )
    db_session.add(Classification(thread_id=domain, category_id=category_id, customer="Someone"))
    db_session.flush()

    assign_customers(db_session, [gmail, stranger, domain])
    db_session.expire_all()

    assert db_session.get(Thread, gmail).customer_id == customer.id
    assert db_session.get(Thread, gmail).assignment_source == AssignmentSource.EMAIL
    assert db_session.get(Thread, stranger).customer_id is None
    assert db_session.get(Thread, stranger).assignment_conflict is False
    stored = db_session.get(Classification, _classification_id(db_session, domain))
    assert stored.category_id == category_id and stored.customer == "Someone"
    detail = admin.get(f"/api/threads/{domain}").json()
    assert detail["assignment"]["customer"] == {"id": customer.id, "name": "Contoso"}
    assert detail["assignment"]["source"] == "domain"
    assert detail["suggestion"] == "Someone"
    assert detail["classification"]["customer"] == "Someone"
    assert detail["category"] == "quote_new"


def test_a_manual_choice_survives_rule_assignment(db_session: Session) -> None:
    contoso = _customer(db_session, "Contoso", ["contoso.example"], [])
    other = _customer(db_session, "Fabrikam", ["fabrikam.example"], [])
    (thread_id,) = prepare(
        db_session, msg("<m@x>", at(2, 9), from_address="boss@contoso.example", subject="Manual")
    )
    thread = db_session.get(Thread, thread_id)
    thread.customer_id = other.id
    thread.assignment_source = AssignmentSource.MANUAL
    db_session.flush()

    assign_customers(db_session, [thread_id])

    db_session.expire_all()
    kept = db_session.get(Thread, thread_id)
    assert kept.customer_id == other.id
    assert kept.assignment_source == AssignmentSource.MANUAL
    assert contoso.id != other.id


def test_preview_waits_and_confirm_moves_history(admin: TestClient, db_session: Session) -> None:
    customer = ok(
        admin.post("/api/customers", json={"name": "Contoso", "domains": ["old.example"]}), 201
    )
    (thread_id,) = prepare(
        db_session, msg("<p@x>", at(2, 9), from_address="a@new.example", subject="Move me")
    )
    assign_customers(db_session, [thread_id])
    db_session.expire_all()
    assert db_session.get(Thread, thread_id).customer_id is None

    preview = ok(
        admin.post(
            f"/api/customers/{customer['id']}/reassignment-preview",
            json={"domains": ["new.example"]},
        )
    )
    db_session.expire_all()
    assert preview[0]["id"] == thread_id
    assert preview[0]["before"]["customer"] is None
    assert preview[0]["after"]["customer"]["name"] == "Contoso"
    assert db_session.get(Thread, thread_id).customer_id is None
    assert db_session.get(Customer, customer["id"]).domains[0].domain == "old.example"
    digest = "/api/digests/daily"
    filters = {"date": "2026-11-02", "customer_id": customer["id"]}
    assert ok(admin.get(digest, params=filters))["total"] == 0

    confirmed = ok(
        admin.post(
            f"/api/customers/{customer['id']}/reassignment", json={"domains": ["new.example"]}
        )
    )
    db_session.expire_all()
    assert confirmed[0]["after"]["source"] == "domain"
    assert db_session.get(Thread, thread_id).customer_id == customer["id"]
    assert [row.domain for row in db_session.get(Customer, customer["id"]).domains] == [
        "new.example"
    ]
    assert ok(admin.get(digest, params=filters))["total"] == 1
    assert ok(admin.get("/api/overview", params=filters))["total"] == 1


def test_a_new_customer_previews_history_before_it_is_saved(
    admin: TestClient, db_session: Session
) -> None:
    contoso = ok(
        admin.post("/api/customers", json={"name": "Contoso", "domains": ["contoso.example"]}), 201
    )
    moved, overlap = prepare(
        db_session,
        msg("<n@x>", at(2, 9), from_address="a@fabrikam.example", subject="New"),
        msg("<o@x>", at(2, 10), from_address="b@mail.contoso.example", subject="Overlap"),
    )
    assign_customers(db_session, [moved, overlap])
    db_session.expire_all()
    assert db_session.get(Thread, overlap).customer_id == contoso["id"]

    proposal = {"name": "Fabrikam", "domains": ["fabrikam.example", "mail.contoso.example"]}
    preview = ok(admin.post("/api/customers/reassignment-preview", json=proposal))

    assert [row["id"] for row in preview] == [moved, overlap]
    assert preview[0]["before"]["customer"] is None
    assert preview[0]["after"]["customer"] == {"id": 0, "name": "Fabrikam"}
    assert preview[1]["before"]["customer"]["name"] == "Contoso"
    assert preview[1]["after"]["customer"] is None
    assert preview[1]["after"]["conflict"] is True
    assert [c["name"] for c in preview[1]["after"]["candidates"]] == ["Fabrikam", "Contoso"]
    db_session.expire_all()
    assert db_session.scalar(select(Customer.id).where(Customer.name == "Fabrikam")) is None
    assert db_session.get(Thread, overlap).customer_id == contoso["id"]


def test_a_creation_preview_checks_the_proposal(admin: TestClient) -> None:
    ok(admin.post("/api/customers", json={"name": "Contoso", "domains": ["contoso.example"]}), 201)

    taken = admin.post("/api/customers/reassignment-preview", json={"name": "contoso"})
    domain = admin.post(
        "/api/customers/reassignment-preview",
        json={"name": "Other", "domains": ["contoso.example"]},
    )
    free = admin.post(
        "/api/customers/reassignment-preview", json={"name": "Other", "domains": ["qq.com"]}
    )

    assert taken.status_code == 409 and taken.json()["error"]["details"][0]["code"] == "name_taken"
    assert domain.json()["error"]["details"][0]["code"] == "domain_taken"
    assert free.json()["error"]["details"] == [
        {"field": "body.domains.0", "code": "free_mail_domain"}
    ]


def test_confirm_leaves_a_manual_thread_and_blocks_delete(
    admin: TestClient, db_session: Session
) -> None:
    customer = ok(admin.post("/api/customers", json={"name": "Contoso"}), 201)
    other = ok(admin.post("/api/customers", json={"name": "Fabrikam"}), 201)
    (thread_id,) = prepare(
        db_session, msg("<k@x>", at(2, 9), from_address="boss@contoso.example", subject="Kept")
    )

    chosen = ok(admin.put(f"/api/threads/{thread_id}/customer", json={"customer_id": other["id"]}))
    assert chosen == {
        "customer": {"id": other["id"], "name": "Fabrikam"},
        "source": "manual",
        "conflict": False,
        "candidates": [],
    }
    confirmed = ok(
        admin.post(
            f"/api/customers/{customer['id']}/reassignment",
            json={"domains": ["contoso.example"]},
        )
    )
    db_session.expire_all()
    assert confirmed == []
    assert db_session.get(Thread, thread_id).customer_id == other["id"]
    assert admin.delete(f"/api/customers/{other['id']}").status_code == 409
    cleared = ok(admin.put(f"/api/threads/{thread_id}/customer", json={"customer_id": None}))
    assert cleared["customer"] is None and cleared["source"] == "manual"
    db_session.expire_all()
    again = ok(admin.post(f"/api/customers/{customer['id']}/reassignment", json={}))
    assert again == []
    assert db_session.get(Thread, thread_id).customer_id is None


def test_a_viewer_cannot_assign_or_reassign(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    customer = ok(api.post("/api/customers", json={"name": "Contoso"}), 201)
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.VIEWER)

    assert (
        api.put("/api/threads/1/customer", json={"customer_id": customer["id"]}).status_code == 403
    )
    assert api.post(f"/api/customers/{customer['id']}/reassignment", json={}).status_code == 403
    preview = api.post("/api/customers/reassignment-preview", json={"name": "Other"})
    assert preview.status_code == 403


def _customer(session: Session, name: str, domains: list[str], emails: list[str]) -> Customer:
    customer = Customer(
        name=name,
        name_key=name.lower(),
        domains=[CustomerDomain(domain=domain) for domain in domains],
        emails=[CustomerEmail(email=email) for email in emails],
    )
    session.add(customer)
    session.flush()
    return customer


def _classification_id(session: Session, thread_id: int) -> int:
    return session.scalar(select(Classification.id).where(Classification.thread_id == thread_id))


def ok(response, status: int = 200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api
