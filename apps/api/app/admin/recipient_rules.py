"""Recipient rules: who receives which digest, set up in the console.

Only admins can read or change them. A change applies from the next digest;
issued digests keep the rule as it was in their snapshot. A rule that has digests cannot be
deleted, only disabled, so its delivery history stays.

A rule may name several groups, categories and customers. An empty side is open.
`include_unassigned` is an explicit customer choice, not the same as leaving customers
empty. `group_id` and `category` still accept one value so the current settings form
keeps working. Archiving a category leaves the rule in place.
"""

from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.admin.auth import AdminUser, DbSession
from app.admin.common import NOT_NULL, Email, GroupInfo, Name, conflict, invalid, unique
from app.core.errors import AppError, ErrorCode
from app.models import Category, Customer, Digest, MailGroup, RecipientRule
from app.models.enums import DigestLanguage, DigestPeriod

logger = structlog.get_logger(__name__)

MAX_RECIPIENTS = 100
MAX_SCOPE = 200
Recipients = Annotated[
    list[Email], Field(min_length=1, max_length=MAX_RECIPIENTS), AfterValidator(unique)
]
ScopeIds = Annotated[list[int] | None, Field(max_length=MAX_SCOPE), NOT_NULL]
ScopeCodes = Annotated[list[str] | None, Field(max_length=MAX_SCOPE), NOT_NULL]

_COLUMNS = {"name", "period", "recipients", "language", "skip_if_empty", "enabled"}
_LOADED = (
    selectinload(RecipientRule.groups),
    selectinload(RecipientRule.categories),
    selectinload(RecipientRule.customers),
)


class RuleCategory(BaseModel):
    code: str
    archived: bool


class RuleCustomer(BaseModel):
    id: int
    name: str


class RecipientRuleItem(BaseModel):
    id: int
    name: str
    period: DigestPeriod
    # One group or category, when the rule has exactly that. Null when the side is open
    # or names more than one; `groups` and `categories` always carry the full choice.
    group: GroupInfo | None
    category: str | None
    groups: list[GroupInfo]
    categories: list[RuleCategory]
    customers: list[RuleCustomer]
    include_unassigned: bool
    recipients: list[str]
    language: DigestLanguage
    skip_if_empty: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class RecipientRuleCreate(BaseModel):
    """Empty lists leave that side open. Send `group_id` or `group_ids`, not both."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    period: DigestPeriod
    group_id: int | None = None
    group_ids: ScopeIds = None
    category: str | None = None
    categories: ScopeCodes = None
    customer_ids: ScopeIds = None
    include_unassigned: bool = False
    recipients: Recipients
    language: DigestLanguage = DigestLanguage.EN
    skip_if_empty: bool = False
    enabled: bool = True


class RecipientRuleUpdate(BaseModel):
    """Fields left out stay as they are. An empty list opens that side."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[Name | None, NOT_NULL] = None
    period: Annotated[DigestPeriod | None, NOT_NULL] = None
    group_id: int | None = None
    group_ids: ScopeIds = None
    category: str | None = None
    categories: ScopeCodes = None
    customer_ids: ScopeIds = None
    include_unassigned: Annotated[bool | None, NOT_NULL] = None
    recipients: Annotated[Recipients | None, NOT_NULL] = None
    language: Annotated[DigestLanguage | None, NOT_NULL] = None
    skip_if_empty: Annotated[bool | None, NOT_NULL] = None
    enabled: Annotated[bool | None, NOT_NULL] = None


def _item(rule: RecipientRule) -> RecipientRuleItem:
    groups = sorted(rule.groups, key=lambda group: (group.address, group.id))
    categories = sorted(rule.categories, key=lambda category: (category.sort_order, category.id))
    customers = sorted(rule.customers, key=lambda customer: (customer.name_key, customer.id))
    return RecipientRuleItem(
        id=rule.id,
        name=rule.name,
        period=rule.period,
        group=GroupInfo.model_validate(groups[0]) if len(groups) == 1 else None,
        category=categories[0].code if len(categories) == 1 else None,
        groups=[GroupInfo.model_validate(group) for group in groups],
        categories=[
            RuleCategory(code=category.code, archived=category.archived_at is not None)
            for category in categories
        ],
        customers=[RuleCustomer(id=customer.id, name=customer.name) for customer in customers],
        include_unassigned=rule.include_unassigned,
        recipients=rule.recipients,
        language=rule.language,
        skip_if_empty=rule.skip_if_empty,
        enabled=rule.enabled,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def _rows(session: Session, model: type, ids: list[int], field: str) -> list:
    wanted = unique(ids)
    if not wanted:
        return []
    found = list(session.scalars(select(model).where(model.id.in_(wanted))))
    if len(found) != len(set(wanted)):
        raise invalid(field, "not_found")
    return found


def _categories(
    session: Session, codes: list[str], field: str, *, kept: set[int]
) -> list[Category]:
    """Unknown codes are rejected. An archived category can stay, but not be newly chosen."""
    wanted = unique(codes)
    if not wanted:
        return []
    found = list(session.scalars(select(Category).where(Category.code.in_(wanted))))
    by_code = {row.code: row for row in found}
    if len(by_code) != len(wanted):
        raise invalid(field, "not_found")
    rows = [by_code[code] for code in wanted]
    for row in rows:
        if row.archived_at is not None and row.id not in kept:
            raise invalid(field, "category_inactive")
    return rows


def _apply_scope(session: Session, rule: RecipientRule, body: BaseModel, *, kept: set[int]) -> None:
    chosen = body.model_fields_set
    if "group_ids" in chosen and "group_id" in chosen:
        raise invalid("body.group_ids", "scope_field_conflict")
    if "categories" in chosen and "category" in chosen:
        raise invalid("body.categories", "scope_field_conflict")
    if "group_ids" in chosen:
        rule.groups = _rows(session, MailGroup, body.group_ids or [], "body.group_ids")
    elif "group_id" in chosen:
        ids = [] if body.group_id is None else [body.group_id]
        rule.groups = _rows(session, MailGroup, ids, "body.group_id")
    if "categories" in chosen:
        rule.categories = _categories(session, body.categories or [], "body.categories", kept=kept)
    elif "category" in chosen:
        codes = [] if body.category is None else [body.category]
        rule.categories = _categories(session, codes, "body.category", kept=kept)
    if "customer_ids" in chosen:
        rule.customers = _rows(session, Customer, body.customer_ids or [], "body.customer_ids")
    if "include_unassigned" in chosen:
        rule.include_unassigned = bool(body.include_unassigned)


def _get(session: Session, rule_id: int) -> RecipientRule:
    rule = session.get(RecipientRule, rule_id, with_for_update=True, options=_LOADED)
    if rule is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return rule


def _log_fields(fields: dict[str, Any]) -> dict[str, Any]:
    return dict(fields)


router = APIRouter(prefix="/api/settings")


@router.get("/recipient-rules", response_model=list[RecipientRuleItem])
def recipient_rules(user: AdminUser, session: DbSession) -> list[RecipientRuleItem]:
    rows = session.scalars(
        select(RecipientRule)
        .options(*_LOADED)
        .order_by(RecipientRule.period, RecipientRule.name, RecipientRule.id)
    )
    return [_item(row) for row in rows]


@router.post("/recipient-rules", response_model=RecipientRuleItem, status_code=201)
def create_recipient_rule(
    body: RecipientRuleCreate, user: AdminUser, session: DbSession
) -> RecipientRuleItem:
    rule = RecipientRule(
        name=body.name,
        period=body.period,
        recipients=body.recipients,
        language=body.language,
        skip_if_empty=body.skip_if_empty,
        enabled=body.enabled,
        include_unassigned=body.include_unassigned,
    )
    _apply_scope(session, rule, body, kept=set())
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
    for name, value in changes.items():
        if name in _COLUMNS:
            setattr(rule, name, value)
    _apply_scope(session, rule, body, kept={category.id for category in rule.categories})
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
