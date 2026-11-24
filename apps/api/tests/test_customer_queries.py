"""Queries count a customer once. They do not change a thread's category."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.customers.assign import assign_customers
from app.models import Category, Classification, Customer, CustomerDomain, CustomerEmail, Thread
from app.models.enums import ThreadStatus, UserRole
from app.models.scope import DepartmentScope
from tests.api_utils import SUPPORT, add_user, seed_threads, sign_in, thread_of
from tests.test_classify import prepare
from tests.test_threads import at, msg

DAY = "2026-11-02"
WEEK = "2026-11-02"


def test_customer_queries_merge_domains_and_leave_free_mail_apart(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    contoso = Customer(
        name="Contoso",
        name_key="contoso",
        domains=[
            CustomerDomain(domain="contoso.example"),
            CustomerDomain(domain="contoso.cn"),
        ],
        emails=[CustomerEmail(email="ada@gmail.com")],
    )
    db_session.add(contoso)
    db_session.flush()
    alpha, beta, ada, bob = prepare(
        db_session,
        msg("<a@x>", at(2, 9), from_address="a@contoso.example", subject="Alpha"),
        msg("<b@x>", at(2, 10), from_address="b@contoso.cn", subject="Beta"),
        msg("<g@x>", at(2, 11), from_address="ada@gmail.com", subject="Ada"),
        msg("<o@x>", at(2, 12), from_address="bob@gmail.com", subject="Bob"),
    )
    category = db_session.scalars(select(Category).where(Category.code == "quote_new")).one()
    for thread_id in (alpha, beta, ada):
        db_session.add(
            Classification(thread_id=thread_id, category_id=category.id, customer="Guessed")
        )
    db_session.get(Thread, beta).status = ThreadStatus.REPLIED
    db_session.flush()
    before = ok(api.get("/api/configs"))["active"]["content_hash"]
    assign_customers(db_session, [alpha, beta, ada, bob])

    overview = ok(api.get("/api/overview", params={"date": DAY}))
    named = {row["name"]: row for row in overview["customers"] if row["name"]}
    unassigned = next(row for row in overview["customers"] if row["id"] is None)
    assert named["Contoso"]["threads"] == 3
    assert named["Contoso"]["unreplied"] == 2
    assert len(named["Contoso"]["trend"]) == 14
    assert named["Contoso"]["trend"][-1] == {"date": DAY, "total": 3}
    assert unassigned["threads"] == 1
    assert len(overview["customers"]) == 2

    one = ok(api.get("/api/overview", params={"date": DAY, "customer_id": contoso.id}))
    assert one["total"] == 3
    assert [row["id"] for row in one["customers"]] == [contoso.id]
    assert _count(one["categories"], "quote_new") == 3

    listed = ok(api.get("/api/threads", params={"customer_id": contoso.id}))
    assert [item["subject"] for item in listed["items"]] == ["Ada", "Beta", "Alpha"]
    loose = ok(api.get("/api/threads", params={"unassigned": True}))
    assert [item["subject"] for item in loose["items"]] == ["Bob"]

    daily = ok(api.get("/api/digests/daily", params={"date": DAY, "customer_id": contoso.id}))
    assert daily["total"] == 3
    assert daily["scope"]["customer"] == {"id": contoso.id, "name": "Contoso"}
    assert _item_categories(daily) == {"quote_new"}
    weekly = ok(api.get("/api/digests/weekly", params={"week": WEEK, "customer_id": contoso.id}))
    assert weekly["total"] == 3
    free = ok(api.get("/api/digests/daily", params={"date": DAY, "unassigned": True}))
    assert [item["subject"] for item in _items(free)] == ["Bob"]

    db_session.expire_all()
    for thread_id in (alpha, beta, ada):
        stored = db_session.scalar(
            select(Classification).where(Classification.thread_id == thread_id)
        )
        assert stored is not None
        assert stored.category_id == category.id
        assert stored.customer == "Guessed"
    assert ok(api.get("/api/configs"))["active"]["content_hash"] == before
    assert api.get("/api/overview", params={"customer_id": 999999}).status_code == 404
    clash = api.get("/api/threads", params={"customer_id": contoso.id, "unassigned": True})
    assert clash.status_code == 422
    assert clash.json()["error"]["details"][0]["code"] == "customer_and_unassigned"


def test_key_customers_are_the_union_and_skip_unassigned(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    groups = seed_threads(db_session)
    north = Customer(name="Northwind", name_key="northwind", key_customer=True)
    fab = Customer(name="Fabrikam", name_key="fabrikam", key_customer=True)
    contoso = Customer(name="Contoso", name_key="contoso")
    db_session.add_all([north, fab, contoso])
    db_session.flush()

    def assign(rfc_id: str, customer: Customer) -> None:
        thread = db_session.get(Thread, thread_of(db_session, rfc_id))
        assert thread is not None
        thread.customer_id = customer.id

    assign("<i@x>", north)
    assign("<q@x>", fab)
    assign("<d@x>", contoso)
    db_session.flush()

    listed = ok(api.get("/api/threads", params={"key_customers": True}))
    assert [item["subject"] for item in listed["items"]] == ["Inquiry", "Quote"]
    quote = next(item for item in listed["items"] if item["subject"] == "Quote")
    inquiry = next(item for item in listed["items"] if item["subject"] == "Inquiry")
    assert quote["priority"] == "high"
    assert inquiry["category"] == "inquiry"

    overview = ok(api.get("/api/overview", params={"date": DAY, "key_customers": True}))
    assert overview["total"] == 2
    assert {row["name"] for row in overview["customers"]} == {"Northwind", "Fabrikam"}
    assert all(row["id"] is not None for row in overview["customers"])
    assert {row["priority"]: row["count"] for row in overview["priorities"]} == {
        "high": 1,
        "medium": 1,
        "low": 0,
    }
    assert _count(overview["categories"], "inquiry") == 1
    assert _count(overview["categories"], "quote_new") == 1

    assert ok(api.get("/api/threads"))["total"] == 5

    bob = add_user(db_session, "bob@example.com", UserRole.VIEWER)
    support = DepartmentScope(name="Support", name_key="support-key")
    support.groups.append(groups[SUPPORT])
    support.members.append(bob)
    db_session.add(support)
    db_session.flush()
    assert api.post("/api/auth/login", json={"email": bob.email}).status_code == 200
    visible = ok(api.get("/api/threads", params={"key_customers": True}))
    assert [item["subject"] for item in visible["items"]] == ["Inquiry"]


def _count(categories: list[dict], code: str) -> int:
    return next(row["count"] for row in categories if row["category"] == code)


def _items(body: dict) -> list[dict]:
    return [
        item
        for section in body["sections"]
        for group in section["categories"]
        for item in group["items"]
    ]


def _item_categories(body: dict) -> set[str]:
    return {item["category"] for item in _items(body)}


def ok(response, status: int = 200):
    assert response.status_code == status, response.text
    return response.json()
