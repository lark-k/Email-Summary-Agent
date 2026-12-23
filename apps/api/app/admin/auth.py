"""Console sign-in: sessions, roles and the signed-in user's own profile.

The `app_user` table is the allow list. `AUTH_MODE=dev` signs in any enabled user by
email alone and is meant for local development only. A session is a random token in an
HttpOnly cookie; the database keeps only its SHA-256 and expiry. Signing out, signing
in over that cookie, or disabling the user ends it at once.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import DEFAULT_SESSION_COOKIE, AuthModeKind, Settings
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode
from app.models import AppUser, UserSession
from app.models.enums import DigestLanguage, UserRole

logger = structlog.get_logger(__name__)

SESSION_COOKIE = DEFAULT_SESSION_COOKIE


def _utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_email(value: str) -> str:
    """Lowercase and trimmed; raises ValueError for something that is not an address."""
    email = value.strip().lower()
    local, _, domain = email.partition("@")
    if not local or not domain or any(c.isspace() for c in email):
        raise ValueError(f"not an email address: {value!r}")
    return email


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(session: Session, user: AppUser, *, ttl: timedelta, now: datetime) -> str:
    """A new session token for `user`; their expired sessions are removed."""
    session.execute(
        delete(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at <= now)
    )
    token = secrets.token_urlsafe(32)
    session.add(
        UserSession(
            user_id=user.id, token_hash=hash_token(token), created_at=now, expires_at=now + ttl
        )
    )
    user.last_login_at = now
    return token


def user_for_token(session: Session, token: str, *, now: datetime) -> AppUser | None:
    """The enabled user of an unexpired session."""
    row = session.scalar(
        select(UserSession)
        .where(UserSession.token_hash == hash_token(token))
        .options(joinedload(UserSession.user))
    )
    if row is None or row.expires_at <= now or not row.user.enabled:
        return None
    return row.user


def end_session(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))


def app_settings(request: Request) -> Settings:
    return request.app.state.settings


DbSession = Annotated[Session, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(app_settings)]


def current_user(request: Request, session: DbSession) -> AppUser:
    token = request.cookies.get(app_settings(request).session_cookie_name)
    user = user_for_token(session, token, now=_utcnow()) if token else None
    if user is None:
        raise AppError(ErrorCode.UNAUTHORIZED, 401)
    return user


SignedInUser = Annotated[AppUser, Depends(current_user)]


def require_console(user: SignedInUser) -> AppUser:
    """General console access is separate from an explicit labeling assignment."""
    if user.role not in (UserRole.ADMIN, UserRole.VIEWER):
        raise AppError(ErrorCode.FORBIDDEN, 403)
    return user


def require_admin(user: SignedInUser) -> AppUser:
    if user.role != UserRole.ADMIN:
        raise AppError(ErrorCode.FORBIDDEN, 403)
    return user


CurrentUser = Annotated[AppUser, Depends(require_console)]
AdminUser = Annotated[AppUser, Depends(require_admin)]


class AuthConfig(BaseModel):
    mode: AuthModeKind


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)


class UserProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str | None
    role: UserRole
    language: DigestLanguage


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: DigestLanguage


router = APIRouter(prefix="/api")


@router.get("/auth/config", response_model=AuthConfig)
def auth_config(settings: AppSettings) -> AuthConfig:
    """Which sign-in the console shows."""
    return AuthConfig(mode=settings.auth_mode)


@router.post("/auth/login", response_model=UserProfile)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: AppSettings,
) -> UserProfile:
    if settings.auth_mode != "dev":
        raise AppError(ErrorCode.NOT_FOUND, 404)
    try:
        email = normalize_email(body.email)
    except ValueError:
        email = None
    user = session.scalar(select(AppUser).where(AppUser.email == email)) if email else None
    if user is None or not user.enabled:
        logger.info("login_failed", mode="dev")
        raise AppError(ErrorCode.LOGIN_FAILED, 401)
    previous = request.cookies.get(settings.session_cookie_name)
    if previous:
        end_session(session, previous)
    ttl = timedelta(hours=settings.session_ttl_hours)
    token = start_session(session, user, ttl=ttl, now=_utcnow())
    from app.learning.audit import record

    record(session, actor_id=user.id, action="login")
    session.commit()
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        path="/",
    )
    logger.info("user_logged_in", user_id=user.id, role=user.role.value, mode="dev")
    return UserProfile.model_validate(user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, session: DbSession, settings: AppSettings) -> Response:
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        end_session(session, token)
        session.commit()
    response = Response(status_code=204)
    response.delete_cookie(
        settings.session_cookie_name,
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        path="/",
    )
    return response


@router.get("/me", response_model=UserProfile)
def me(user: SignedInUser) -> UserProfile:
    return UserProfile.model_validate(user)


@router.patch("/me", response_model=UserProfile)
def update_me(body: ProfileUpdate, user: SignedInUser, session: DbSession) -> UserProfile:
    user.language = body.language
    session.commit()
    return UserProfile.model_validate(user)
