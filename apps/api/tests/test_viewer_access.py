"""A viewer stays on the four mail pages, and a new sign-in drops the previous session."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.admin.auth import SESSION_COOKIE
from app.models.enums import UserRole
from app.models.scope import DepartmentScope
from tests.api_utils import SALES, SUPPORT, add_user, seed_threads, sign_in

REFUSED = (
    "/api/settings/general",
    "/api/settings/priorities",
    "/api/settings/recipient-rules",
    "/api/settings/filters",
    "/api/review",
    "/api/exclusions",
    "/api/jobs",
    "/api/digests",
    "/api/digests/1",
    "/api/annotations/pending",
    "/api/configs",
    "/api/configs/diff",
    "/api/configs/history",
    "/api/suggestions",
    "/api/suggestions/1",
    "/api/examples",
    "/api/example-sets/1",
    "/api/evaluations",
    "/api/evaluations/comparison",
    "/api/evaluations/estimate?target=active",
    "/api/reprocess/proposals",
    "/api/reprocess/estimate?date_from=2026-11-01&date_to=2026-11-02",
    "/api/metrics/operations",
    "/api/metrics/trend",
    "/api/batch-jobs",
    "/api/batch-jobs/1",
    "/api/scopes",
)


def _subjects(api: TestClient, **params: object) -> set[str]:
    response = api.get("/api/threads", params=params)
    assert response.status_code == 200, response.text
    return {item["subject"] for item in response.json()["items"]}


def test_a_viewer_cannot_open_admin_pages_and_an_admin_still_can(
    api: TestClient, db_session: Session
) -> None:
    seed_threads(db_session)
    sign_in(api, db_session, UserRole.VIEWER)
    thread_id = api.get("/api/threads").json()["items"][0]["id"]
    allowed = [
        "/api/me",
        "/api/overview",
        "/api/threads",
        f"/api/threads/{thread_id}",
        f"/api/threads/{thread_id}/annotations",
        "/api/digests/daily",
        "/api/digests/weekly",
        "/api/settings/groups",
        "/api/categories",
        "/api/customers",
    ]

    for path in allowed:
        assert api.get(path).status_code == 200, path
    for path in REFUSED:
        response = api.get(path)
        assert response.status_code == 403, path
        assert response.json() == {"error": {"code": "forbidden"}}
    assert "Demo elsewhere" not in _subjects(api)

    admin = TestClient(api.app, raise_server_exceptions=False)
    sign_in(admin, db_session, UserRole.ADMIN)
    for path in (
        "/api/settings/general",
        "/api/settings/priorities",
        "/api/review",
        "/api/exclusions",
        "/api/jobs",
        "/api/digests",
        "/api/annotations/pending",
        "/api/configs",
        "/api/scopes",
        "/api/metrics/trend",
    ):
        assert admin.get(path).status_code == 200, path
    assert "Demo elsewhere" in _subjects(admin)


def test_logout_and_account_switch_drop_the_previous_mail(
    api: TestClient, db_session: Session
) -> None:
    groups = seed_threads(db_session)
    alice = add_user(db_session, "alice@example.com")
    bob = add_user(db_session, "bob@example.com")
    sales = DepartmentScope(name="Sales", name_key="sales")
    sales.groups.append(groups[SALES])
    sales.members.append(alice)
    support = DepartmentScope(name="Support", name_key="support")
    support.groups.append(groups[SUPPORT])
    support.members.append(bob)
    db_session.add_all([sales, support])
    db_session.flush()

    assert api.post("/api/auth/login", json={"email": alice.email}).status_code == 200
    stale = api.cookies[SESSION_COOKIE]
    assert _subjects(api) == {"Inquiry", "Old quote", "Quote"}
    assert _subjects(api, q="alice@example.com") == {"Quote"}

    assert api.post("/api/auth/login", json={"email": bob.email}).status_code == 200
    assert _subjects(api) == {"Demo", "Inquiry"}
    assert _subjects(api, q="alice@example.com") == set()
    assert _subjects(api, q="elsewhere") == set()
    assert _subjects(api, q="SSO") == set()
    assert _subjects(api, q="Demo") == {"Demo"}
    previous = TestClient(api.app, raise_server_exceptions=False)
    previous.cookies.set(SESSION_COOKIE, stale)
    assert previous.get("/api/threads").status_code == 401
    assert previous.get("/api/overview").status_code == 401
    assert previous.get("/api/digests/daily").status_code == 401

    assert api.post("/api/auth/logout").status_code == 204
    assert api.get("/api/threads").status_code == 401
    assert api.get("/api/overview").status_code == 401
    assert api.get("/api/digests/weekly").status_code == 401
