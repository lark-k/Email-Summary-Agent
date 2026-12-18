"""Google sign-in for the console.

The browser is sent to Google with a random `state`, kept in an HttpOnly cookie.
The callback accepts the code only when that cookie matches, so another site cannot
finish the sign-in. The account must belong to a configured company domain and to an
enabled user; the allow list is `app_user`. The session then expires like any other.
"""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx2
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from google.auth.transport import Request as GoogleRequest
from google.oauth2 import id_token
from sqlalchemy import select

from app.admin.auth import (
    AppSettings,
    DbSession,
    end_session,
    normalize_email,
    start_session,
)
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.audit import record
from app.models import AppUser

STATE_COOKIE = "email_digest_oauth_state"
NEXT_COOKIE = "email_digest_oauth_next"
_STATE_SECONDS = 600
_LOGIN = "/login?error=login_failed"
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_SCOPES = "openid email profile"

STATE_COOKIE = "email_digest_oauth_state"
NEXT_COOKIE = "email_digest_oauth_next"
_STATE_SECONDS = 600
_LOGIN = "/login?error=login_failed"
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_SCOPES = "openid email profile"


@dataclass(frozen=True, slots=True)
class GoogleAccount:
    email: str
    email_verified: bool
    hosted_domain: str | None


class GoogleIdentity:
    """Turns an authorization code into the account Google asserts."""

    def profile(self, code: str, redirect_uri: str) -> GoogleAccount:
        raise NotImplementedError


class HttpGoogleIdentity(GoogleIdentity):
    def __init__(self, settings: Settings, http: httpx2.Client | None = None) -> None:
        self.settings = settings
        self._http = http or httpx2.Client(timeout=30)

    def profile(self, code: str, redirect_uri: str) -> GoogleAccount:
        secret = (
            self.settings.google_client_secret.get_secret_value()
            if self.settings.google_client_secret
            else ""
        )
        if not self.settings.google_client_id or not secret:
            raise AppError(ErrorCode.LOGIN_FAILED, 401)
        try:
            response = self._http.post(
                _TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self.settings.google_client_id,
                    "client_secret": secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
        except httpx2.HTTPError as exc:
            raise AppError(ErrorCode.LOGIN_FAILED, 401) from exc
        if response.status_code >= 400:
            raise AppError(ErrorCode.LOGIN_FAILED, 401)
        try:
            token = response.json().get("id_token")
        except ValueError as exc:
            raise AppError(ErrorCode.LOGIN_FAILED, 401) from exc
        if not isinstance(token, str):
            raise AppError(ErrorCode.LOGIN_FAILED, 401)
        try:
            claims = id_token.verify_oauth2_token(
                token, _HttpxGoogleRequest(self._http), self.settings.google_client_id
            )
        except Exception as exc:
            raise AppError(ErrorCode.LOGIN_FAILED, 401) from exc
        hosted = claims.get("hd")
        return GoogleAccount(
            email=str(claims.get("email") or ""),
            email_verified=claims.get("email_verified") is True,
            hosted_domain=hosted if isinstance(hosted, str) else None,
        )


class _HttpxGoogleRequest(GoogleRequest):
    def __init__(self, http: httpx2.Client) -> None:
        self._http = http

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
        response = self._http.request(
            method, url, content=body, headers=headers, timeout=timeout or 30
        )
        return _Response(response.status_code, response.headers, response.content)


class _Response:
    def __init__(self, status: int, headers, data: bytes) -> None:
        self.status = status
        self.headers = headers
        self.data = data


router = APIRouter(prefix="/api")


def safe_next(value: str | None) -> str:
    """A path on this site. Anything else, including another host, becomes the overview."""
    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or value.startswith("/\\")
        or value == "/login"
        or value.startswith("/login?")
    ):
        return "/overview"
    return value


def authorization_url(settings: Settings, state: str, redirect_uri: str) -> str:
    query = {
        "client_id": settings.google_client_id or "",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": _SCOPES,
        "state": state,
        "prompt": "select_account",
    }
    domains = settings.company_domains
    if len(domains) == 1:
        query["hd"] = domains[0]
    return f"{_AUTH_URL}?{urlencode(query)}"


def redirect_uri(settings: Settings) -> str:
    if settings.google_redirect_uri:
        return settings.google_redirect_uri
    return f"{settings.console_base_url.rstrip('/')}/api/auth/google/callback"


def accept_google_account(session, account: GoogleAccount, settings: Settings) -> AppUser | None:
    """The enabled allow-list user, or None when the account may not sign in."""
    if not account.email_verified:
        return None
    try:
        email = normalize_email(account.email)
    except ValueError:
        return None
    allowed = {domain.lower() for domain in settings.company_domains}
    if email.partition("@")[2] not in allowed:
        return None
    if account.hosted_domain and account.hosted_domain.lower() not in allowed:
        return None
    user = session.scalar(select(AppUser).where(AppUser.email == email))
    if user is None or not user.enabled:
        return None
    return user


def _cookie(
    response: RedirectResponse, name: str, value: str, settings: Settings, *, max_age: int
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        path="/",
    )


def _clear(response: RedirectResponse, name: str, settings: Settings) -> None:
    response.delete_cookie(
        name, httponly=True, samesite="lax", secure=settings.session_cookie_secure, path="/"
    )


@router.get("/auth/google/start")
def google_start(settings: AppSettings, next: str = "/overview") -> RedirectResponse:
    if settings.auth_mode != "google":
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if not settings.google_client_id or settings.google_client_secret is None:
        return RedirectResponse(_LOGIN, status_code=302)
    state = secrets.token_urlsafe(32)
    target = safe_next(next)
    response = RedirectResponse(
        authorization_url(settings, state, redirect_uri(settings)), status_code=302
    )
    _cookie(response, STATE_COOKIE, state, settings, max_age=_STATE_SECONDS)
    _cookie(response, NEXT_COOKIE, target, settings, max_age=_STATE_SECONDS)
    return response


@router.get("/auth/google/callback")
def google_callback(
    request: Request,
    session: DbSession,
    settings: AppSettings,
    code: str = "",
    state: str = "",
) -> RedirectResponse:
    if settings.auth_mode != "google":
        raise AppError(ErrorCode.NOT_FOUND, 404)
    expected = request.cookies.get(STATE_COOKIE)
    target = safe_next(request.cookies.get(NEXT_COOKIE))
    failure = RedirectResponse(_LOGIN, status_code=302)
    _clear(failure, STATE_COOKIE, settings)
    _clear(failure, NEXT_COOKIE, settings)
    if (
        not code
        or not expected
        or len(expected) != len(state)
        or not secrets.compare_digest(expected, state)
    ):
        return failure
    identity = getattr(request.app.state, "google_identity", None) or HttpGoogleIdentity(settings)
    try:
        account = identity.profile(code, redirect_uri(settings))
        user = accept_google_account(session, account, settings)
    except AppError:
        return failure
    if user is None:
        return failure
    previous = request.cookies.get(settings.session_cookie_name)
    if previous:
        end_session(session, previous)
    ttl = timedelta(hours=settings.session_ttl_hours)
    token = start_session(session, user, ttl=ttl, now=datetime.now(UTC))
    record(session, actor_id=user.id, action="login")
    session.commit()
    response = RedirectResponse(target, status_code=302)
    _clear(response, STATE_COOKIE, settings)
    _clear(response, NEXT_COOKIE, settings)
    _cookie(
        response, settings.session_cookie_name, token, settings, max_age=int(ttl.total_seconds())
    )
    return response
