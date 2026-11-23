"""A department scope decides which threads a viewer can read. It does not reclassify them."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Category,
    Classification,
    ConfigState,
    Customer,
    EffectiveConfig,
    MailGroup,
    Thread,
)
from app.models.enums import UserRole
from app.models.scope import DepartmentScope
from tests.api_utils import add_user, sign_in
from tests.test_classify import prepare
from tests.test_threads import at, msg, reply

SALES = "sales-scope@example.com"
SUPPORT = "support-scope@example.com"


def test_scopes_combine_with_or_across_and_within_each_dimension(
    api: TestClient, db_session: Session
) -> None:
    admin = sign_in(api, db_session)
    sales, support = _groups(db_session)
    quote = _category(db_session, "quote_new")
    demo = _category(db_session, "demo")
    contoso = Customer(name="Contoso", name_key="contoso")
    db_session.add(contoso)
    db_session.flush()
    quote_sales, demo_sales, quote_support, both, unknown = prepare(
        db_session,
        msg("<q@s>", at(2, 9), subject="Sales quote", to_addresses=[SALES]),
        msg("<d@s>", at(2, 10), subject="Sales demo", to_addresses=[SALES]),
        msg("<q@u>", at(2, 11), subject="Support quote", to_addresses=[SUPPORT]),
        msg("<both@x>", at(2, 12), subject="Both groups", to_addresses=[SALES, SUPPORT]),
        reply("<support-reply@x>", at(2, 12), "<both@x>", to_addresses=[SUPPORT]),
        msg("<u@x>", at(2, 13), subject="Unknown source", to_addresses=["other@partner.example"]),
    )
    _classify(db_session, quote_sales, quote, contoso.id)
    _classify(db_session, demo_sales, demo, None)
    _classify(db_session, quote_support, quote, contoso.id)
    _classify(db_session, both, quote, contoso.id)
    scores = [{"code": "quote_new", "probability": 0.55}, {"code": "demo", "probability": 0.45}]
    classification = db_session.scalars(
        select(Classification).where(Classification.thread_id == both)
    ).one()
    classification.category_scores = scores
    before = ok(api.get("/api/configs"))["active"]["content_hash"]
    viewer = add_user(db_session, "viewer@example.com")
    only_sales = ok(
        api.post(
            "/api/scopes",
            json={
                "name": "Sales quotes",
                "group_ids": [sales.id],
                "category_ids": [quote.id],
                "customer_ids": [contoso.id],
                "user_ids": [viewer.id],
            },
        ),
        201,
    )
    scope = db_session.get_one(DepartmentScope, only_sales["id"])
    admin_detail = ok(api.get(f"/api/threads/{both}"))
    assert admin_detail["message_count"] == 2
    assert admin_detail["category_scores"] == scores
    assert api.post("/api/auth/login", json={"email": viewer.email}).status_code == 200

    assert _subjects(api, "/api/threads") == ["Both groups", "Sales quote"]
    assert api.get(f"/api/threads/{quote_support}").status_code == 404
    assert api.get(f"/api/threads/{unknown}").status_code == 404
    detail = ok(api.get(f"/api/threads/{both}"))
    assert [group["address"] for group in detail["groups"]] == [SALES]
    assert detail["category"] == "quote_new"
    assert detail["message_count"] == 1
    assert detail["category_scores"] == scores[:1]
    visible = ok(api.get("/api/threads"))["items"]
    assert next(item for item in visible if item["id"] == both)["category_scores"] == scores[:1]
    assert [row["rfc_message_id"] for row in detail["messages"]] == ["<both@x>"]
    overview = ok(api.get("/api/overview", params={"date": "2026-11-02"}))
    assert overview["total"] == 2
    daily = ok(api.get("/api/digests/daily", params={"date": "2026-11-02"}))
    assert daily["total"] == 2
    weekly = ok(api.get("/api/digests/weekly", params={"week": "2026-11-02"}))
    assert weekly["total"] == 2
    assert [group["address"] for group in ok(api.get("/api/settings/groups"))] == [SALES]
    assert [item["code"] for item in ok(api.get("/api/categories"))] == ["quote_new"]
    assert [item["id"] for item in ok(api.get("/api/customers"))] == [contoso.id]

    wider = _scope(db_session, "Support", [support], [], [], [viewer])
    assert "Support quote" in _subjects(api, "/api/threads")
    assert ok(api.get(f"/api/threads/{both}"))["message_count"] == 2
    assert api.get(f"/api/threads/{demo_sales}").status_code == 404
    assert api.post("/api/auth/logout").status_code == 204
    assert api.get(f"/api/threads/{both}").status_code == 401
    assert api.post("/api/auth/login", json={"email": admin.email}).status_code == 200
    assert ok(api.get(f"/api/threads/{demo_sales}"))["subject"] == "Sales demo"
    assert api.post("/api/auth/login", json={"email": viewer.email}).status_code == 200
    assert api.get(f"/api/threads/{demo_sales}").status_code == 404
    db_session.delete(scope)
    db_session.delete(wider)
    db_session.flush()
    assert ok(api.get("/api/threads"))["total"] == 0
    db_session.expire_all()
    stored = db_session.scalar(
        select(Classification).where(Classification.thread_id == quote_sales)
    )
    assert stored is not None and stored.category_id == quote.id and stored.customer == "Contoso"
    state = db_session.get(ConfigState, 1)
    assert state is not None
    active = db_session.get(EffectiveConfig, state.active_id)
    assert active is not None and active.content_hash == before


def test_direct_annotation_id_of_a_hidden_thread_is_not_found(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    sales, support = _groups(db_session)
    (thread_id,) = prepare(
        db_session, msg("<h@x>", at(2, 9), subject="Hidden", to_addresses=[support.address])
    )
    annotation = ok(
        api.post(
            f"/api/threads/{thread_id}/annotations",
            json={"stage": "parsing", "field": "customer", "value": "Other", "reason": "no"},
        ),
        201,
    )
    viewer = sign_in(api, db_session, UserRole.VIEWER, open_scope=False)
    _scope(db_session, "Sales only", [sales], [], [], [viewer])
    assert api.get(f"/api/threads/{thread_id}").status_code == 404
    assert api.get(f"/api/threads/{thread_id}/annotations").status_code == 404
    assert api.get(f"/api/annotations/{annotation['id']}/confirmations").status_code == 404


def test_an_admin_still_sees_mail_from_an_unknown_group(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    (thread_id,) = prepare(
        db_session,
        msg("<only@x>", at(2, 9), subject="Unknown source", to_addresses=["a@b.example"]),
    )
    assert ok(api.get(f"/api/threads/{thread_id}"))["subject"] == "Unknown source"
    viewer = sign_in(api, db_session, UserRole.VIEWER, open_scope=True)
    assert viewer.role == UserRole.VIEWER
    assert api.get(f"/api/threads/{thread_id}").status_code == 404


def _groups(session: Session) -> list[MailGroup]:
    found = list(session.scalars(select(MailGroup).where(MailGroup.address.in_([SALES, SUPPORT]))))
    if len(found) == 2:
        return sorted(found, key=lambda group: group.address)
    groups = [MailGroup(address=SALES, name="Sales"), MailGroup(address=SUPPORT, name="Support")]
    session.add_all(groups)
    session.flush()
    return groups


def _category(session: Session, code: str) -> Category:
    return session.scalars(select(Category).where(Category.code == code)).one()


def _classify(
    session: Session, thread_id: int, category: Category, customer_id: int | None
) -> None:
    session.add(Classification(thread_id=thread_id, category_id=category.id, customer="Contoso"))
    session.get(Thread, thread_id).customer_id = customer_id
    session.flush()


def _scope(session, name, groups, categories, customers, users) -> DepartmentScope:
    scope = DepartmentScope(name=name, name_key=name.lower())
    scope.groups = groups
    scope.categories = categories
    scope.customers = customers
    scope.members = users
    session.add(scope)
    session.flush()
    return scope


def _subjects(api: TestClient, path: str) -> list[str]:
    return [item["subject"] for item in ok(api.get(path))["items"]]


def ok(response, status: int = 200):
    assert response.status_code == status, response.text
    return response.json()


def test_scope_user_picker_is_admin_only(api: TestClient, db_session: Session) -> None:
    admin = sign_in(api, db_session)
    response = api.get("/api/scopes/users")
    assert response.status_code == 200
    row = next(row for row in response.json() if row["id"] == admin.id)
    assert set(row) == {"id", "email", "name", "role", "enabled"}
    assert row["email"] == admin.email
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.get("/api/scopes/users").status_code == 403
