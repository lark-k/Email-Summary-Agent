"""Google sign-in and encrypted mailbox refresh tokens. No test contacts Google."""

from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.admin.auth import SESSION_COOKIE
from app.admin.google_auth import (
    STATE_COOKIE,
    GoogleAccount,
    accept_google_account,
    authorization_url,
    safe_next,
)
from app.connectors.gmail_api import GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE, GmailSyncError
from app.connectors.oauth_tokens import (
    RefreshTokenAuthorizer,
    decrypt_refresh_token,
    refresh_access_token,
    save_refresh_token,
)
from app.core.config import Settings
from app.models.gmail_oauth import GmailOAuthToken
from tests.api_utils import ADMIN, add_user
from tests.test_auth import configure

KEY = Fernet.generate_key().decode()
NOW = datetime(2026, 11, 20, tzinfo=UTC)


class FakeGoogle:
    def __init__(self, account: GoogleAccount) -> None:
        self.account = account
        self.codes: list[str] = []

    def profile(self, code: str, redirect_uri: str) -> GoogleAccount:
        self.codes.append(code)
        return self.account


def _ready(app: FastAPI) -> None:
    configure(
        app,
        auth_mode="google",
        google_client_id="client",
        google_client_secret="secret",
        company_domains=["example.com"],
        console_base_url="http://localhost:18080",
    )


class TestSignInRules:
    def test_only_a_verified_company_account_on_the_allow_list_gets_in(
        self, db_session: Session
    ) -> None:
        add_user(db_session, ADMIN)
        settings = Settings(_env_file=None, company_domains=["example.com"], auth_mode="google")

        assert accept_google_account(
            db_session,
            GoogleAccount(ADMIN, True, "example.com"),
            settings,
        )
        assert (
            accept_google_account(db_session, GoogleAccount(ADMIN, False, "example.com"), settings)
            is None
        )
        assert (
            accept_google_account(
                db_session,
                GoogleAccount("ada@other.example", True, "other.example"),
                settings,
            )
            is None
        )
        assert (
            accept_google_account(
                db_session, GoogleAccount("missing@example.com", True, "example.com"), settings
            )
            is None
        )

    def test_a_disabled_user_stays_out(self, db_session: Session) -> None:
        add_user(db_session, ADMIN, enabled=False)
        settings = Settings(_env_file=None, company_domains=["example.com"])

        assert (
            accept_google_account(db_session, GoogleAccount(ADMIN, True, "example.com"), settings)
            is None
        )

    def test_next_stays_on_this_site(self) -> None:
        assert safe_next("/jobs?status=failed") == "/jobs?status=failed"
        assert safe_next("https://evil.example") == "/overview"
        assert safe_next("//evil.example") == "/overview"
        assert safe_next("/login?next=/jobs") == "/overview"

    def test_the_authorization_url_asks_only_for_identity(self) -> None:
        settings = Settings(
            _env_file=None,
            google_client_id="client",
            company_domains=["example.com"],
            console_base_url="http://localhost:18080",
        )

        url = authorization_url(
            settings, "state-1", "http://localhost:18080/api/auth/google/callback"
        )

        assert "client_id=client" in url
        assert "state=state-1" in url
        assert "hd=example.com" in url
        assert "gmail." not in url


class TestCallback:
    def test_matching_state_starts_a_session_and_returns(
        self, app: FastAPI, api: TestClient, db_session: Session
    ) -> None:
        _ready(app)
        add_user(db_session, ADMIN, name="Ada")
        app.state.google_identity = FakeGoogle(GoogleAccount(ADMIN, True, "example.com"))
        start = api.get("/api/auth/google/start", params={"next": "/jobs"}, follow_redirects=False)

        assert start.status_code == 302
        assert "accounts.google.com" in start.headers["location"]
        state = start.cookies[STATE_COOKIE]
        done = api.get(
            "/api/auth/google/callback",
            params={"code": "auth-code", "state": state},
            follow_redirects=False,
        )

        assert done.status_code == 302
        assert done.headers["location"] == "/jobs"
        assert SESSION_COOKIE in done.cookies
        assert api.get("/api/me").json()["email"] == ADMIN
        me = api.get("/api/me").json()
        assert me["name"] == "Ada"

    def test_a_mismatched_state_is_refused(
        self, app: FastAPI, api: TestClient, db_session: Session
    ) -> None:
        _ready(app)
        add_user(db_session, ADMIN)
        app.state.google_identity = FakeGoogle(GoogleAccount(ADMIN, True, "example.com"))
        api.get("/api/auth/google/start", follow_redirects=False)

        done = api.get(
            "/api/auth/google/callback",
            params={"code": "auth-code", "state": "forged"},
            follow_redirects=False,
        )

        assert done.status_code == 302
        assert done.headers["location"] == "/login?error=login_failed"
        assert api.get("/api/me").status_code == 401

    def test_dev_mode_has_no_google_redirect(self, api: TestClient) -> None:
        assert api.get("/api/auth/google/start", follow_redirects=False).status_code == 404

    def test_the_session_expires(self, app: FastAPI, api: TestClient, db_session: Session) -> None:
        _ready(app)
        configure(app, session_ttl_hours=2)
        add_user(db_session, ADMIN)
        app.state.google_identity = FakeGoogle(GoogleAccount(ADMIN, True, "example.com"))
        start = api.get("/api/auth/google/start", follow_redirects=False)
        done = api.get(
            "/api/auth/google/callback",
            params={"code": "c", "state": start.cookies[STATE_COOKIE]},
            follow_redirects=False,
        )

        assert "Max-Age=7200" in done.headers["set-cookie"]
        from sqlalchemy import select

        from app.models import UserSession

        stored = db_session.scalars(select(UserSession)).one()
        assert abs(stored.expires_at - (datetime.now(UTC) + timedelta(hours=2))) < timedelta(
            minutes=1
        )


class TestRefreshTokens:
    def test_a_stored_token_is_encrypted_and_refreshed_with_its_own_scope(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        settings = Settings(
            _env_file=None,
            gmail_auth="oauth",
            google_client_id="client",
            google_client_secret="secret",
            google_token_key=KEY,
        )
        save_refresh_token(db_session, "collector", "refresh-secret", key=KEY)
        db_session.flush()
        stored = db_session.scalars(select(GmailOAuthToken)).one()
        assert b"refresh-secret" not in stored.ciphertext
        assert decrypt_refresh_token(KEY, stored.ciphertext) == "refresh-secret"

        def handler(request: httpx2.Request) -> httpx2.Response:
            body = request.content.decode()
            assert "refresh-secret" in body
            assert "client_secret=secret" in body
            return httpx2.Response(
                200, json={"access_token": "ya29.read", "scope": GMAIL_READONLY_SCOPE}
            )

        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        authorizer = RefreshTokenAuthorizer(factory, settings, "collector", http)

        assert authorizer.authorization() == "Bearer ya29.read"
        assert authorizer.scopes == (GMAIL_READONLY_SCOPE,)

    def test_a_wider_scope_is_refused(
        self, db_session: Session, factory: sessionmaker[Session]
    ) -> None:
        settings = Settings(
            _env_file=None,
            gmail_auth="oauth",
            google_client_id="client",
            google_client_secret="secret",
            google_token_key=KEY,
        )
        save_refresh_token(db_session, "collector", "refresh-secret", key=KEY)
        db_session.flush()
        http = httpx2.Client(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    json={
                        "access_token": "ya29.wide",
                        "scope": f"{GMAIL_READONLY_SCOPE} {GMAIL_SEND_SCOPE}",
                    },
                )
            )
        )
        authorizer = RefreshTokenAuthorizer(factory, settings, "collector", http)

        with pytest.raises(GmailSyncError, match="^unauthorized$"):
            authorizer.authorization()

    def test_a_revoked_token_is_unauthorized(self) -> None:
        http = httpx2.Client(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(400, json={"error": "invalid_grant"})
            )
        )

        with pytest.raises(GmailSyncError, match="^unauthorized$"):
            refresh_access_token(http, refresh_token="r", client_id="c", client_secret="s")


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
