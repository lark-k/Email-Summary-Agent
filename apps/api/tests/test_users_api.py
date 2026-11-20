"""Administrators maintain the console allow list. Viewers cannot, and a row is never deleted."""

import io
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.cli import main
from app.core.config import Settings
from app.models import AppSetting, AppUser, AuditEvent, UserSession
from app.models.enums import UserRole
from tests.api_utils import add_user, sign_in


def company(api: TestClient, domains: list[str] | None = None) -> None:
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"company_domains": ["example.com"] if domains is None else domains}
    )


def detail(response: Any) -> str:
    return response.json()["error"]["details"][0]["code"]


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def test_a_viewer_and_a_stranger_are_refused(api: TestClient, db_session: Session) -> None:
    assert api.get("/api/users").status_code == 401
    email = {"email": "ada@example.com"}
    assert api.post("/api/users/validate-email", json=email).status_code == 401

    sign_in(api, db_session, UserRole.VIEWER)
    assert api.get("/api/users").status_code == 403
    assert api.post("/api/users", json=email).status_code == 403
    assert api.post("/api/users/validate-email", json=email).status_code == 403
    assert api.patch("/api/users/1", json={"enabled": False}).status_code == 403
    assert api.get("/api/users").json()["error"]["code"] == "forbidden"


def test_an_administrator_adds_and_updates_by_email(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    company(api)

    created = api.post("/api/users", json={"email": " Ada@Example.com "})
    assert created.status_code == 201
    assert created.json()["role"] == "viewer"
    assert created.json()["enabled"] is True
    assert created.json()["name"] is None
    user_id = created.json()["id"]

    renamed = api.post(
        "/api/users", json={"email": "ada@example.com", "name": "Ada", "role": "admin"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["id"] == user_id
    assert (renamed.json()["name"], renamed.json()["role"]) == ("Ada", "admin")

    kept = api.post("/api/users", json={"email": "ada@example.com", "role": "admin"})
    assert kept.json()["name"] == "Ada"
    cleared = api.post("/api/users", json={"email": "ada@example.com", "name": None})
    assert cleared.json()["name"] is None
    assert cleared.json()["role"] == "admin"

    emails = [row["email"] for row in api.get("/api/users").json()]
    assert emails == sorted(emails)
    assert "ada@example.com" in emails
    added = db_session.scalar(select(AuditEvent).where(AuditEvent.action == "user_added"))
    assert added is not None and added.subject_id == str(user_id)


def test_company_domain_rules(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    company(api, ["gmail.com", "example.com"])

    free = api.post("/api/users", json={"email": "ada@gmail.com"})
    assert free.status_code == 422
    assert detail(free) == "user_free_mail"
    outside = api.post("/api/users", json={"email": "ada@other.test"})
    assert detail(outside) == "user_outside_company"
    assert api.post("/api/users", json={"email": "ada"}).status_code == 422
    assert detail(api.post("/api/users", json={"email": "ada"})) == "invalid"

    nested = api.post("/api/users", json={"email": "ada@mail.example.com"})
    assert nested.status_code == 201
    assert nested.json()["email"] == "ada@mail.example.com"

    db_session.add(AppSetting(id=1, company_domains=["acme.example"]))
    db_session.flush()
    saved = api.post("/api/users", json={"email": "ada@example.com"})
    assert detail(saved) == "user_outside_company"
    accepted = api.post("/api/users", json={"email": "ada@acme.example"})
    assert accepted.status_code == 201


def test_preflight_uses_the_active_domains_and_does_not_create_a_user(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    company(api, ["gmail.com", "example.com"])
    assert api.get("/api/configs").status_code == 200
    candidate = api.patch("/api/settings/general", json={"company_domains": ["candidate.test"]})
    assert candidate.status_code == 200

    def check(email: str) -> Any:
        return api.post("/api/users/validate-email", json={"email": email})

    assert check(" Ada@Mail.Example.com ").status_code == 204
    assert detail(check("ada@candidate.test")) == "user_outside_company"
    assert detail(check("ada@gmail.com")) == "user_free_mail"
    assert detail(check("ada")) == "invalid_email"
    assert all(row["email"] != "ada@mail.example.com" for row in api.get("/api/users").json())


def test_create_only_does_not_update_or_reenable_an_existing_user(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    company(api)
    url = "/api/users?create_only=true"
    user = api.post(url, json={"email": "ada@example.com", "name": "Ada"})
    assert user.status_code == 201
    disabled = api.patch(f"/api/users/{user.json()['id']}", json={"enabled": False}).json()

    duplicate = api.post(url, json={"email": " ADA@example.com ", "role": "admin"})
    assert duplicate.status_code == 409
    assert detail(duplicate) == "user_email_taken"
    assert disabled in api.get("/api/users").json()


def test_a_free_mail_user_can_be_disabled_but_not_turned_back_on(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session)
    company(api)
    person = add_user(db_session, "ada@gmail.com")

    assert detail(api.patch(f"/api/users/{person.id}", json={"name": "Ada"})) == "user_free_mail"
    disabled = api.patch(f"/api/users/{person.id}", json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert detail(api.patch(f"/api/users/{person.id}", json={"enabled": True})) == "user_free_mail"


def test_disabling_ends_the_session_and_keeps_the_row(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    company(api)
    created = api.post("/api/users", json={"email": "ada@example.com", "name": "Ada"})
    user_id = created.json()["id"]
    other = TestClient(api.app, raise_server_exceptions=False)
    assert other.post("/api/auth/login", json={"email": "ada@example.com"}).status_code == 200
    assert other.get("/api/me").status_code == 200

    disabled = api.patch(f"/api/users/{user_id}", json={"enabled": False, "name": "Ada"})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert other.get("/api/me").status_code == 401
    assert other.post("/api/auth/login", json={"email": "ada@example.com"}).status_code == 401
    assert api.delete(f"/api/users/{user_id}").status_code == 405

    db_session.expire_all()
    row = db_session.get(AppUser, user_id)
    assert row is not None and row.enabled is False
    assert row.name == "Ada"
    sessions = db_session.scalars(select(UserSession).where(UserSession.user_id == user_id)).all()
    assert sessions == []

    restored = api.patch(f"/api/users/{user_id}", json={"enabled": True})
    assert restored.status_code == 200
    assert restored.json() == {**created.json(), "enabled": True}
    assert other.get("/api/me").status_code == 401
    assert other.post("/api/auth/login", json={"email": "ada@example.com"}).status_code == 200


def test_patch_does_not_re_enable(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session)
    company(api)
    user_id = api.post("/api/users", json={"email": "ada@example.com", "name": "Ada"}).json()["id"]
    api.patch(f"/api/users/{user_id}", json={"enabled": False})

    renamed = api.patch(f"/api/users/{user_id}", json={"name": "Ada L"})
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["enabled"]) == ("Ada L", False)


def test_the_last_admin_and_your_own_account_stay(api: TestClient, db_session: Session) -> None:
    admin = sign_in(api, db_session)
    company(api)
    second = api.post("/api/users", json={"email": "boss@example.com", "role": "admin"})
    second_id = second.json()["id"]

    assert detail(api.patch(f"/api/users/{admin.id}", json={"enabled": False})) == (
        "cannot_disable_self"
    )
    assert api.get("/api/me").status_code == 200
    demoted = api.patch(f"/api/users/{second_id}", json={"role": "viewer"})
    assert demoted.status_code == 200
    assert demoted.json()["role"] == "viewer"

    assert detail(api.patch(f"/api/users/{admin.id}", json={"role": "viewer"})) == "last_admin"
    assert detail(api.patch(f"/api/users/{admin.id}", json={"enabled": False})) == (
        "cannot_disable_self"
    )
    db_session.expire_all()
    assert db_session.get(AppUser, admin.id).role is UserRole.ADMIN
    assert api.patch(f"/api/users/{second_id}", json={"enabled": False}).status_code == 200
    assert api.patch("/api/users/999999", json={"name": "Missing"}).status_code == 404
    assert api.patch(f"/api/users/{admin.id}", json={"email": "other@example.com"}).status_code == (
        422
    )


def test_the_command_and_the_api_write_the_same_row(
    api: TestClient,
    db_session: Session,
    factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
) -> None:
    sign_in(api, db_session)
    company(api)
    settings = Settings(_env_file=None, company_domains=["example.com"])
    out = io.StringIO()
    code = main(
        ["users", "add", "ada@example.com", "--name", "Ada", "--role", "viewer"],
        settings=settings,
        session_factory=factory,
        out=out,
    )
    assert (code, out.getvalue()) == (0, "added ada@example.com (viewer, enabled)\n")

    listed = next(row for row in api.get("/api/users").json() if row["email"] == "ada@example.com")
    assert (listed["name"], listed["role"], listed["enabled"]) == ("Ada", "viewer", True)

    updated = api.post(
        "/api/users", json={"email": "ada@example.com", "name": "Ada L", "role": "admin"}
    )
    assert updated.status_code == 200
    again = io.StringIO()
    assert main(["users", "list"], settings=settings, session_factory=factory, out=again) == 0
    assert "ada@example.com\tadmin\ten\tenabled\tAda L\n" in again.getvalue()

    assert (
        main(["users", "add", "ada@gmail.com"], settings=settings, session_factory=factory, out=out)
        == 2
    )
    assert "user_free_mail" in capsys.readouterr().err
