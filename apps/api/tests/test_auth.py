from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin import AdminUser, CurrentUser
from app.admin.auth import SESSION_COOKIE, hash_token, normalize_email
from app.models import AppUser, UserSession
from app.models.enums import DigestLanguage, UserRole
from tests.api_utils import ADMIN, VIEWER, add_user, sign_in


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    @app.get("/_test/admin")
    def admin_only(user: AdminUser) -> dict[str, str]:
        return {"email": user.email}

    @app.get("/_test/member")
    def any_member(user: CurrentUser) -> dict[str, str]:
        return {"email": user.email}

    return app


def sessions(session: Session) -> list[UserSession]:
    session.expire_all()
    return list(session.scalars(select(UserSession).order_by(UserSession.id)))


def configure(app: FastAPI, **changes: object) -> None:
    app.state.settings = app.state.settings.model_copy(update=changes)


class TestModels:
    def test_defaults(self, db_session: Session) -> None:
        user = AppUser(email=ADMIN)
        db_session.add(user)
        db_session.flush()
        db_session.refresh(user)

        assert (user.role, user.language, user.enabled) == (
            UserRole.VIEWER,
            DigestLanguage.EN,
            True,
        )
        assert user.last_login_at is None

    def test_email_is_unique_and_lowercase(self, db_session: Session) -> None:
        add_user(db_session, ADMIN)
        with pytest.raises(IntegrityError):
            add_user(db_session, ADMIN)
        db_session.rollback()

        with pytest.raises(IntegrityError):
            add_user(db_session, "Admin@example.com")
        db_session.rollback()

    def test_sessions_go_with_their_user(self, db_session: Session) -> None:
        user = add_user(db_session, ADMIN)
        now = datetime.now(UTC)
        db_session.add(
            UserSession(
                user_id=user.id, token_hash="x" * 64, created_at=now, expires_at=now + timedelta(1)
            )
        )
        db_session.flush()

        db_session.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": user.id})

        assert sessions(db_session) == []

    def test_session_must_expire_after_creation(self, db_session: Session) -> None:
        user = add_user(db_session, ADMIN)
        now = datetime.now(UTC)
        db_session.add(
            UserSession(user_id=user.id, token_hash="y" * 64, created_at=now, expires_at=now)
        )

        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()


class TestNormalizeEmail:
    def test_trims_and_lowercases(self) -> None:
        assert normalize_email("  Admin@Example.COM ") == "admin@example.com"

    @pytest.mark.parametrize("value", ["", "admin", "@example.com", "admin@", "a b@example.com"])
    def test_rejects_non_addresses(self, value: str) -> None:
        with pytest.raises(ValueError):
            normalize_email(value)


class TestLogin:
    def test_parallel_console_keeps_its_own_session(
        self, app: FastAPI, api: TestClient, db_session: Session
    ) -> None:
        add_user(db_session, ADMIN)
        assert api.post("/api/auth/login", json={"email": ADMIN}).status_code == 200
        original = api.cookies[SESSION_COOKIE]
        configure(app, session_cookie_name="email_license_lab_session")
        assert api.get("/_test/member").status_code == 401
        assert api.post("/api/auth/login", json={"email": ADMIN}).status_code == 200
        assert api.cookies["email_license_lab_session"] != original
        assert api.get("/_test/member").status_code == 200
        assert api.post("/api/auth/logout").status_code == 204
        assert api.get("/_test/member").status_code == 401
        assert api.cookies[SESSION_COOKIE] == original
        configure(app, session_cookie_name=SESSION_COOKIE)
        assert api.get("/_test/member").status_code == 200

    def test_config_names_the_sign_in_mode(self, api: TestClient) -> None:
        assert api.get("/api/auth/config").json() == {"mode": "dev"}

    def test_signs_in_a_registered_user(self, api: TestClient, db_session: Session) -> None:
        user = add_user(db_session, ADMIN, UserRole.ADMIN, name="Ada")

        response = api.post("/api/auth/login", json={"email": " Admin@Example.com "})

        assert response.status_code == 200
        assert response.json() == {
            "id": user.id,
            "email": ADMIN,
            "name": "Ada",
            "role": "admin",
            "language": "en",
        }
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{SESSION_COOKIE}=")
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Max-Age=43200" in cookie
        assert "Path=/" in cookie
        assert "Secure" not in cookie

        token = response.cookies[SESSION_COOKIE]
        (stored,) = sessions(db_session)
        assert stored.user_id == user.id
        assert stored.token_hash == hash_token(token) != token
        expected = datetime.now(UTC) + timedelta(hours=12)
        assert abs(stored.expires_at - expected) < timedelta(minutes=1)
        db_session.refresh(user)
        assert user.last_login_at is not None

    def test_secure_cookie_when_configured(
        self, app: FastAPI, api: TestClient, db_session: Session
    ) -> None:
        configure(app, session_cookie_secure=True, session_ttl_hours=2)
        add_user(db_session, ADMIN)

        cookie = api.post("/api/auth/login", json={"email": ADMIN}).headers["set-cookie"]

        assert "Secure" in cookie
        assert "Max-Age=7200" in cookie

    @pytest.mark.parametrize("email", ["nobody@example.com", "not-an-address"])
    def test_refuses_unknown_users(self, api: TestClient, db_session: Session, email: str) -> None:
        add_user(db_session, ADMIN)

        response = api.post("/api/auth/login", json={"email": email})

        assert response.status_code == 401
        assert response.json() == {"error": {"code": "login_failed"}}
        assert "set-cookie" not in response.headers
        assert sessions(db_session) == []

    def test_refuses_disabled_users(self, api: TestClient, db_session: Session) -> None:
        add_user(db_session, ADMIN, enabled=False)

        response = api.post("/api/auth/login", json={"email": ADMIN})

        assert response.json() == {"error": {"code": "login_failed"}}

    def test_requires_an_email(self, api: TestClient) -> None:
        response = api.post("/api/auth/login", json={})

        assert response.status_code == 422
        assert response.json()["error"]["details"] == [{"field": "body.email", "code": "missing"}]

    def test_not_available_with_google_sign_in(
        self, app: FastAPI, api: TestClient, db_session: Session
    ) -> None:
        configure(app, auth_mode="google")
        add_user(db_session, ADMIN, UserRole.ADMIN)

        response = api.post("/api/auth/login", json={"email": ADMIN})

        assert response.status_code == 404
        assert api.get("/api/auth/config").json() == {"mode": "google"}

    def test_removes_the_users_expired_sessions(self, api: TestClient, db_session: Session) -> None:
        user = add_user(db_session, ADMIN)
        past = datetime.now(UTC) - timedelta(days=2)
        db_session.add(
            UserSession(
                user_id=user.id,
                token_hash=hash_token("old"),
                created_at=past,
                expires_at=past + timedelta(hours=12),
            )
        )
        db_session.flush()

        api.post("/api/auth/login", json={"email": ADMIN})

        assert [s.token_hash for s in sessions(db_session)] != [hash_token("old")]
        assert len(sessions(db_session)) == 1


class TestSession:
    def test_me_requires_sign_in(self, api: TestClient) -> None:
        response = api.get("/api/me")

        assert response.status_code == 401
        assert response.json() == {"error": {"code": "unauthorized"}}

    def test_me_returns_the_signed_in_user(self, api: TestClient, db_session: Session) -> None:
        user = sign_in(api, db_session, UserRole.VIEWER)

        response = api.get("/api/me")

        assert response.status_code == 200
        assert response.json()["id"] == user.id
        assert response.json()["role"] == "viewer"

    def test_unknown_token_is_refused(self, api: TestClient) -> None:
        api.cookies.set(SESSION_COOKIE, "forged")

        assert api.get("/api/me").status_code == 401

    def test_expired_session_is_refused(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session)
        past = datetime.now(UTC) - timedelta(days=1)
        db_session.execute(
            update(UserSession).values(created_at=past - timedelta(hours=1), expires_at=past)
        )

        assert api.get("/api/me").status_code == 401

    def test_disabling_a_user_ends_their_session(
        self, api: TestClient, db_session: Session
    ) -> None:
        user = sign_in(api, db_session)
        db_session.execute(update(AppUser).where(AppUser.id == user.id).values(enabled=False))

        assert api.get("/api/me").status_code == 401

    def test_logout_ends_the_session(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session)

        response = api.post("/api/auth/logout")

        assert response.status_code == 204
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f'{SESSION_COOKIE}=""') and "Max-Age=0" in cookie
        assert sessions(db_session) == []
        assert api.get("/api/me").status_code == 401

    def test_logout_keeps_other_sessions(self, api: TestClient, db_session: Session) -> None:
        user = sign_in(api, db_session)
        other = TestClient(api.app, raise_server_exceptions=False)
        other.post("/api/auth/login", json={"email": user.email})

        api.post("/api/auth/logout")

        assert other.get("/api/me").status_code == 200
        assert len(sessions(db_session)) == 1

    def test_signing_in_ends_the_cookie_already_presented(
        self, api: TestClient, db_session: Session
    ) -> None:
        first = sign_in(api, db_session, UserRole.VIEWER)
        stale = api.cookies[SESSION_COOKIE]
        second = add_user(db_session, "other@example.com", UserRole.ADMIN)
        response = api.post("/api/auth/login", json={"email": "not-a-user@example.com"})

        assert response.status_code == 401
        assert api.get("/api/me").json()["id"] == first.id
        response = api.post("/api/auth/login", json={"email": second.email})

        assert response.status_code == 200
        assert api.get("/api/me").json()["id"] == second.id
        other = TestClient(api.app, raise_server_exceptions=False)
        other.cookies.set(SESSION_COOKIE, stale)
        assert other.get("/api/me").status_code == 401
        assert other.get("/api/threads").status_code == 401
        assert [row.user_id for row in sessions(db_session)] == [second.id]

    def test_logout_without_session(self, api: TestClient) -> None:
        assert api.post("/api/auth/logout").status_code == 204


class TestRoles:
    def test_admin_passes_both_checks(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session, UserRole.ADMIN)

        assert api.get("/_test/admin").json() == {"email": ADMIN}
        assert api.get("/_test/member").json() == {"email": ADMIN}

    def test_viewer_is_read_only(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session, UserRole.VIEWER)

        response = api.get("/_test/admin")

        assert response.status_code == 403
        assert response.json() == {"error": {"code": "forbidden"}}
        assert api.get("/_test/member").json() == {"email": VIEWER}

    def test_anonymous_is_unauthorized_before_forbidden(self, api: TestClient) -> None:
        assert api.get("/_test/admin").status_code == 401


class TestProfile:
    @pytest.mark.parametrize("role", list(UserRole))
    def test_every_user_saves_their_language(
        self, api: TestClient, db_session: Session, role: UserRole
    ) -> None:
        user = sign_in(api, db_session, role)

        response = api.patch("/api/me", json={"language": "zh-CN"})

        assert response.status_code == 200
        assert response.json()["language"] == "zh-CN"
        db_session.refresh(user)
        assert user.language is DigestLanguage.ZH_CN
        assert api.get("/api/me").json()["language"] == "zh-CN"

    def test_rejects_unknown_languages(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session)

        response = api.patch("/api/me", json={"language": "fr"})

        assert response.status_code == 422
        assert response.json()["error"]["details"] == [{"field": "body.language", "code": "enum"}]

    def test_cannot_change_the_role(self, api: TestClient, db_session: Session) -> None:
        user = sign_in(api, db_session, UserRole.VIEWER)

        response = api.patch("/api/me", json={"language": "en", "role": "admin"})

        assert response.status_code == 422
        db_session.refresh(user)
        assert user.role is UserRole.VIEWER

    def test_requires_sign_in(self, api: TestClient) -> None:
        assert api.patch("/api/me", json={"language": "zh-CN"}).status_code == 401
