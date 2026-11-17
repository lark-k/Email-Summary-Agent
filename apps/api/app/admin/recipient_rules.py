"""Recipient rules: who receives which digest, set up in the console.

Both roles can read them; only admins change them. A change applies from the next digest;
issued digests keep the rule as it was in their snapshot. A rule that has digests cannot be
deleted, only disabled, so its delivery history stays.
"""

from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.admin.auth import AdminUser, CurrentUser, DbSession
from app.admin.common import NOT_NULL, Email, GroupInfo, Name, conflict, invalid, unique
from app.core.errors import AppError, ErrorCode
from app.models import Category, Digest, MailGroup, RecipientRule
from app.models.enums import DigestLanguage, DigestPeriod

logger = structlog.get_logger(__name__)

MAX_RECIPIENTS = 100
Recipients = Annotated[
    list[Email], Field(min_length=1, max_length=MAX_RECIPIENTS), AfterValidator(unique)
]


class RecipientRuleItem(BaseModel):
    id: int
    name: str
    period: DigestPeriod
    # Null means every group, or every category; set both to narrow to their intersection.
    group: GroupInfo | None
    category: str | None
    recipients: list[str]
    language: DigestLanguage
    skip_if_empty: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class RecipientRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    period: DigestPeriod
    group_id: int | None = None
    category: str | None = None
    recipients: Recipients
    language: DigestLanguage = DigestLanguage.EN
    skip_if_empty: bool = False
    enabled: bool = True


class RecipientRuleUpdate(BaseModel):
    """Fields left out stay as they are; `group_id` or `category` null means all."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[Name | None, NOT_NULL] = None
    period: Annotated[DigestPeriod | None, NOT_NULL] = None
    group_id: int | None = None
    category: str | None = None
    recipients: Annotated[Recipients | None, NOT_NULL] = None
    language: Annotated[DigestLanguage | None, NOT_NULL] = None
    skip_if_empty: Annotated[bool | None, NOT_NULL] = None
    enabled: Annotated[bool | None, NOT_NULL] = None


def _item(rule: RecipientRule) -> RecipientRuleItem:
    return RecipientRuleItem(
        id=rule.id,
        name=rule.name,
        period=rule.period,
        group=GroupInfo.model_validate(rule.mail_group) if rule.mail_group else None,
        category=rule.category.code if rule.category else None,
        recipients=rule.recipients,
        language=rule.language,
        skip_if_empty=rule.skip_if_empty,
        enabled=rule.enabled,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def _columns(session: Session, fields: dict[str, Any]) -> dict[str, Any]:
    """Request fields as `recipient_rule` columns; unknown groups or categories are invalid."""
    columns = dict(fields)
    if "group_id" in columns:
        group_id = columns.pop("group_id")
        if group_id is not None and session.get(MailGroup, group_id) is None:
            raise invalid("body.group_id", "not_found")
        columns["mail_group_id"] = group_id
    if "category" in columns:
        code = columns.pop("category")
        category_id = None
        if code is not None:
            found = session.scalar(select(Category).where(Category.code == code))
            if found is None:
                raise invalid("body.category", "not_found")
            if found.archived_at is not None:
                raise invalid("body.category", "category_inactive")
            category_id = found.id
        columns["category_id"] = category_id
    return columns


def _get(session: Session, rule_id: int) -> RecipientRule:
    rule = session.get(RecipientRule, rule_id, with_for_update=True)
    if rule is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return rule


def _log_fields(fields: dict[str, Any]) -> dict[str, Any]:
    return dict(fields)


router = APIRouter(prefix="/api/settings")


@router.get("/recipient-rules", response_model=list[RecipientRuleItem])
def recipient_rules(user: CurrentUser, session: DbSession) -> list[RecipientRuleItem]:
    rows = session.scalars(
        select(RecipientRule)
        .options(selectinload(RecipientRule.mail_group), selectinload(RecipientRule.category))
        .order_by(RecipientRule.period, RecipientRule.name, RecipientRule.id)
    )
    return [_item(r) for r in rows]


@router.post("/recipient-rules", response_model=RecipientRuleItem, status_code=201)
def create_recipient_rule(
    body: RecipientRuleCreate, user: AdminUser, session: DbSession
) -> RecipientRuleItem:
    rule = RecipientRule(**_columns(session, body.model_dump()))
    session.add(rule)
    session.commit()
    session.refresh(rule)
    logger.info(
        "recipient_rule_added", user_id=user.id, rule_id=rule.id, **_log_fields(body.model_dump())
    )
    return _item(rule)


@router.patch("/recipient-rules/{rule_id}", response_model=RecipientRuleItem)
def update_recipient_rule(
    rule_id: int, body: RecipientRuleUpdate, user: AdminUser, session: DbSession
) -> RecipientRuleItem:
    rule = _get(session, rule_id)
    changes = body.model_dump(include=body.model_fields_set)
    for name, value in _columns(session, changes).items():
        setattr(rule, name, value)
    session.commit()
    session.refresh(rule)
    logger.info("recipient_rule_changed", user_id=user.id, rule_id=rule.id, **_log_fields(changes))
    return _item(rule)


@router.delete("/recipient-rules/{rule_id}", status_code=204)
def delete_recipient_rule(rule_id: int, user: AdminUser, session: DbSession) -> Response:
    rule = _get(session, rule_id)
    issued = select(Digest.id).where(Digest.recipient_rule_id == rule.id).limit(1)
    if session.scalar(issued) is not None:
        raise conflict("rule_has_digests")
    session.delete(rule)
    session.commit()
    logger.info("recipient_rule_deleted", user_id=user.id, rule_id=rule_id)
    return Response(status_code=204)
