"""Allow list of console users.

An administrator adds or updates someone by email, or disables them. The row stays:
nothing deletes a user. The address must belong to a configured company domain, and a
free-mail domain is refused. Disabling ends that user's sessions immediately.

The signed-in administrator cannot disable their own account, and a change cannot leave
the console without an enabled administrator. The command line uses these same rules.

`POST /api/users` matches `users add`: it creates or updates the name and role, and it
re-enables the user. `PATCH /api/users/{id}` changes only the fields it is given, so a
disabled user stays disabled unless `enabled` is true.

Rejected input carries one of these detail codes: `user_free_mail`,
`user_outside_company`, `last_admin`, `cannot_disable_self`.
"""

from collections.abc import Collection
from typing import Any

import structlog
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin.auth import AdminUser, AppSettings, DbSession, normalize_email
from app.admin.common import Name, conflict, invalid
from app.core.config import Settings
from app.core.console_settings import load_company_domains
from app.core.errors import AppError, ErrorCode
from app.customers.rules import FREE_MAIL_DOMAINS
from app.learning.audit import record
from app.models import AppUser, UserSession
from app.models.enums import DigestLanguage, UserRole
from app.pipeline.filters import matching_domain

logger = structlog.get_logger(__name__)


class UserItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str | None
    role: UserRole
    enabled: bool
    language: DigestLanguage


class UserEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)


class UserWrite(UserEmail):
    """Create a user, or update and re-enable the user with this email."""

    name: Name | None = None
    role: UserRole | None = None


class UserUpdate(BaseModel):
    """Change only the fields that were sent."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    role: UserRole | None = None
    enabled: bool | None = None


def user_email_problem(email: str, company_domains: Collection[str]) -> str | None:
    """Why this address cannot join the allow list, or None when it can."""
    domain = email.rpartition("@")[2].lower()
    if matching_domain(domain, FREE_MAIL_DOMAINS):
        return "user_free_mail"
    allowed = [item.lower() for item in company_domains]
    if matching_domain(domain, allowed) is None:
        return "user_outside_company"
    return None


def upsert_user(
    session: Session,
    settings: Settings,
    *,
    email: str,
    name: str | None,
    role: UserRole | None,
    actor_id: int | None,
    set_name: bool,
    create_only: bool = False,
) -> tuple[AppUser, bool]:
    """Add `email`, or update and re-enable that user. Returns the row and whether it is new."""
    email = normalize_email(email)
    admin_ids = _lock_enabled_admins(session)
    _require_company_email(session, settings, email)
    user = session.scalar(select(AppUser).where(AppUser.email == email).with_for_update())
    if user is None:
        user = AppUser(
            email=email,
            role=role or UserRole.VIEWER,
            name=_clean_name(name) if set_name else None,
            enabled=True,
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError:
            raise conflict("user_email_taken" if create_only else "email_taken") from None
        _audit(session, actor_id=actor_id, action="user_added", user=user, before=None)
        logger.info("user_added", actor_id=actor_id, user_id=user.id, role=user.role.value)
        return user, True
    if create_only:
        raise conflict("user_email_taken")
    _apply(
        session,
        user,
        admin_ids=admin_ids,
        actor_id=actor_id,
        role=role or user.role,
        enabled=True,
        name=name,
        set_name=set_name,
    )
    return user, False


def update_user(
    session: Session,
    settings: Settings,
    user_id: int,
    *,
    actor_id: int | None,
    name: str | None,
    role: UserRole | None,
    enabled: bool | None,
    fields: set[str],
) -> AppUser:
    """Change name, role, or enabled. Omitted fields stay as they are."""
    admin_ids = _lock_enabled_admins(session)
    user = session.scalar(select(AppUser).where(AppUser.id == user_id).with_for_update())
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if not fields:
        return user
    if "role" in fields and role is None:
        raise invalid("body.role", "invalid")
    if "enabled" in fields and enabled is None:
        raise invalid("body.enabled", "invalid")
    new_role = role if "role" in fields else user.role
    new_enabled = enabled if "enabled" in fields else user.enabled
    assert new_role is not None
    assert new_enabled is not None
    if new_enabled:
        _require_company_email(session, settings, user.email)
    _apply(
        session,
        user,
        admin_ids=admin_ids,
        actor_id=actor_id,
        role=new_role,
        enabled=new_enabled,
        name=name,
        set_name="name" in fields,
    )
    return user


def disable_user(session: Session, *, email: str, actor_id: int | None) -> tuple[AppUser, int]:
    """Disable `email` and end their sessions. Returns the row and how many sessions ended."""
    email = email.strip().lower()
    admin_ids = _lock_enabled_admins(session)
    user = session.scalar(select(AppUser).where(AppUser.email == email).with_for_update())
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    ended = _apply(
        session,
        user,
        admin_ids=admin_ids,
        actor_id=actor_id,
        role=user.role,
        enabled=False,
        name=None,
        set_name=False,
    )
    return user, ended


def _require_company_email(session: Session, settings: Settings, email: str) -> None:
    domains = load_company_domains(session, settings.company_domains)
    problem = user_email_problem(email, domains)
    if problem is not None:
        raise invalid("body.email", problem)


def _lock_enabled_admins(session: Session) -> list[int]:
    """Lock every enabled administrator, in id order, so two demotions cannot both succeed."""
    return list(
        session.scalars(
            select(AppUser.id)
            .where(AppUser.role == UserRole.ADMIN, AppUser.enabled.is_(True))
            .order_by(AppUser.id)
            .with_for_update()
        )
    )


def _refuse_last_admin(
    admin_ids: list[int], user: AppUser, *, role: UserRole, enabled: bool
) -> None:
    losing = (
        user.role == UserRole.ADMIN and user.enabled and (role != UserRole.ADMIN or not enabled)
    )
    if not losing:
        return
    if any(admin_id != user.id for admin_id in admin_ids):
        return
    field = "body.role" if role != UserRole.ADMIN else "body.enabled"
    raise invalid(field, "last_admin")


def _clean_name(name: str | None) -> str | None:
    if name is None:
        return None
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 200:
        raise invalid("body.name", "invalid")
    return cleaned


def _end_sessions(session: Session, user_id: int) -> int:
    result = session.execute(delete(UserSession).where(UserSession.user_id == user_id))
    return int(result.rowcount or 0)


def _snapshot(user: AppUser) -> dict[str, Any]:
    return {
        "email": user.email,
        "name": user.name,
        "role": user.role.value,
        "enabled": user.enabled,
    }


def _audit(
    session: Session,
    *,
    actor_id: int | None,
    action: str,
    user: AppUser,
    before: dict[str, Any] | None,
) -> None:
    record(
        session,
        actor_id=actor_id,
        action=action,
        subject_type="user",
        subject_id=user.id,
        before=before,
        after=_snapshot(user),
    )


def _apply(
    session: Session,
    user: AppUser,
    *,
    admin_ids: list[int],
    actor_id: int | None,
    role: UserRole,
    enabled: bool,
    name: str | None,
    set_name: bool,
) -> int:
    if actor_id is not None and actor_id == user.id and not enabled:
        raise invalid("body.enabled", "cannot_disable_self")
    _refuse_last_admin(admin_ids, user, role=role, enabled=enabled)
    cleaned = _clean_name(name) if set_name else user.name
    before = _snapshot(user)
    ended = _end_sessions(session, user.id) if not enabled else 0
    user.role = role
    user.enabled = enabled
    user.name = cleaned
    if before == _snapshot(user) and ended == 0:
        return 0
    action = "user_disabled" if not enabled and (before["enabled"] or ended) else "user_updated"
    _audit(session, actor_id=actor_id, action=action, user=user, before=before)
    logger.info(action, actor_id=actor_id, user_id=user.id, role=user.role.value)
    return ended


router = APIRouter(prefix="/api/users")


def _item(user: AppUser) -> UserItem:
    return UserItem.model_validate(user)


@router.get("", response_model=list[UserItem])
def list_users(actor: AdminUser, session: DbSession) -> list[UserItem]:
    rows = session.scalars(select(AppUser).order_by(AppUser.email, AppUser.id))
    return [_item(row) for row in rows]


@router.post("/validate-email", status_code=204)
def validate_user_email(
    body: UserEmail, actor: AdminUser, session: DbSession, settings: AppSettings
) -> None:
    """Check the current allow-list rules without saving a user."""
    try:
        email = normalize_email(body.email)
    except ValueError:
        raise invalid("body.email", "invalid_email") from None
    _require_company_email(session, settings, email)


@router.post("", response_model=UserItem)
def save_user(
    body: UserWrite,
    response: Response,
    actor: AdminUser,
    session: DbSession,
    settings: AppSettings,
    create_only: bool = False,
) -> UserItem:
    try:
        user, created = upsert_user(
            session,
            settings,
            email=body.email,
            name=body.name,
            role=body.role,
            actor_id=actor.id,
            set_name="name" in body.model_fields_set,
            create_only=create_only,
        )
    except ValueError:
        raise invalid("body.email", "invalid") from None
    item = _item(user)
    session.commit()
    response.status_code = 201 if created else 200
    return item


@router.patch("/{user_id}", response_model=UserItem)
def patch_user(
    user_id: int,
    body: UserUpdate,
    actor: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> UserItem:
    user = update_user(
        session,
        settings,
        user_id,
        actor_id=actor.id,
        name=body.name,
        role=body.role,
        enabled=body.enabled,
        fields=set(body.model_fields_set),
    )
    item = _item(user)
    session.commit()
    return item
