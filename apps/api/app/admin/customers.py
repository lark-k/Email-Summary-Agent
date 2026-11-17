"""Customer master data. Saving it does not change classification or assign threads.

Both roles can read. Only an admin can create, edit or delete. A domain and a special
email each belong to one customer. Company domains and free-mail domains are refused.
"""

from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import NOT_NULL, Domain, Email, Name, conflict, unique
from app.core.config import Settings
from app.core.console_settings import load_company_domains, load_console_settings
from app.core.errors import AppError, ErrorCode
from app.customers.rules import domain_problem, email_problem
from app.learning.audit import record
from app.models import Customer, CustomerDomain, CustomerEmail

logger = structlog.get_logger(__name__)

MAX_RULES = 50
Domains = Annotated[list[Domain], Field(max_length=MAX_RULES), AfterValidator(unique)]
Emails = Annotated[list[Email], Field(max_length=MAX_RULES), AfterValidator(unique)]

_TAKEN = {
    "uq_customer_name_key": "name_taken",
    "uq_customer_domain_domain": "domain_taken",
    "uq_customer_email_email": "email_taken",
}


class CustomerItem(BaseModel):
    id: int
    name: str
    key_customer: bool
    domains: list[str]
    emails: list[str]
    created_at: datetime
    updated_at: datetime


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    key_customer: bool = False
    domains: Domains = Field(default_factory=list)
    emails: Emails = Field(default_factory=list)


class CustomerUpdate(BaseModel):
    """Fields left out stay as they are. An empty list clears that rule."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[Name | None, NOT_NULL] = None
    key_customer: Annotated[bool | None, NOT_NULL] = None
    domains: Annotated[Domains | None, NOT_NULL] = None
    emails: Annotated[Emails | None, NOT_NULL] = None


def _item(customer: Customer) -> CustomerItem:
    return CustomerItem(
        id=customer.id,
        name=customer.name,
        key_customer=customer.key_customer,
        domains=sorted(row.domain for row in customer.domains),
        emails=sorted(row.email for row in customer.emails),
        created_at=customer.created_at,
        updated_at=customer.updated_at,
    )


def _state(customer: Customer) -> dict[str, Any]:
    return {
        "name": customer.name,
        "key_customer": customer.key_customer,
        "domains": sorted(row.domain for row in customer.domains),
        "emails": sorted(row.email for row in customer.emails),
    }


def _company_domains(session: Session, settings: Settings) -> frozenset[str]:
    """Domains that are internal in the working copy or in the active snapshot."""
    console = load_console_settings(session, settings)
    active = load_company_domains(session, settings.company_domains)
    return frozenset(domain.lower() for domain in (*console.company_domains, *active))


def _reject(domains: list[str], emails: list[str], company: frozenset[str]) -> None:
    problems: list[dict[str, str]] = []
    for index, domain in enumerate(domains):
        code = domain_problem(domain, company)
        if code is not None:
            problems.append({"field": f"body.domains.{index}", "code": code})
    for index, email in enumerate(emails):
        code = email_problem(email, company)
        if code is not None:
            problems.append({"field": f"body.emails.{index}", "code": code})
    if problems:
        raise AppError(ErrorCode.VALIDATION_FAILED, 422, problems)


def _name_taken(session: Session, name: str, customer_id: int | None) -> None:
    query = select(Customer.id).where(Customer.name_key == name.lower())
    if customer_id is not None:
        query = query.where(Customer.id != customer_id)
    if session.scalar(query.limit(1)) is not None:
        raise conflict("name_taken")


def _rule_taken(
    session: Session,
    column: Any,
    values: list[str],
    customer_id: int | None,
    code: str,
) -> None:
    if not values:
        return
    owner = CustomerDomain if column is CustomerDomain.domain else CustomerEmail
    query = select(column).where(column.in_(values))
    if customer_id is not None:
        query = query.where(owner.customer_id != customer_id)
    if session.scalar(query.limit(1)) is not None:
        raise conflict(code)


def _available(
    session: Session, domains: list[str], emails: list[str], customer_id: int | None
) -> None:
    _rule_taken(session, CustomerDomain.domain, domains, customer_id, "domain_taken")
    _rule_taken(session, CustomerEmail.email, emails, customer_id, "email_taken")


def _conflict_from(exc: IntegrityError) -> AppError:
    name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    return conflict(_TAKEN.get(name or "", "customer_conflict"))


def _replace_domains(customer: Customer, domains: list[str]) -> None:
    current = {row.domain: row for row in customer.domains}
    customer.domains = [
        current[domain] if domain in current else CustomerDomain(domain=domain)
        for domain in sorted(domains)
    ]


def _replace_emails(customer: Customer, emails: list[str]) -> None:
    current = {row.email: row for row in customer.emails}
    customer.emails = [
        current[email] if email in current else CustomerEmail(email=email)
        for email in sorted(emails)
    ]


def _get(session: Session, customer_id: int, *, lock: bool) -> Customer:
    customer = session.get(Customer, customer_id, with_for_update=lock)
    if customer is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return customer


router = APIRouter(prefix="/api/customers")


@router.get("", response_model=list[CustomerItem])
def list_customers(user: CurrentUser, session: DbSession) -> list[CustomerItem]:
    rows = session.scalars(
        select(Customer)
        .options(selectinload(Customer.domains), selectinload(Customer.emails))
        .order_by(Customer.name_key, Customer.id)
    )
    return [_item(row) for row in rows]


@router.post("", response_model=CustomerItem, status_code=201)
def create_customer(
    body: CustomerCreate, user: AdminUser, session: DbSession, settings: AppSettings
) -> CustomerItem:
    company = _company_domains(session, settings)
    _reject(body.domains, body.emails, company)
    _name_taken(session, body.name, None)
    _available(session, body.domains, body.emails, None)
    customer = Customer(
        name=body.name,
        name_key=body.name.lower(),
        key_customer=body.key_customer,
        created_by_id=user.id,
        domains=[CustomerDomain(domain=domain) for domain in sorted(body.domains)],
        emails=[CustomerEmail(email=email) for email in sorted(body.emails)],
    )
    session.add(customer)
    try:
        session.flush()
    except IntegrityError as exc:
        raise _conflict_from(exc) from None
    record(
        session,
        actor_id=user.id,
        action="customer_created",
        subject_type="customer",
        subject_id=customer.id,
        after=_state(customer),
    )
    session.commit()
    session.refresh(customer)
    logger.info(
        "customer_added",
        user_id=user.id,
        customer_id=customer.id,
        domains=len(body.domains),
        emails=len(body.emails),
        key_customer=customer.key_customer,
    )
    return _item(customer)


@router.get("/{customer_id}", response_model=CustomerItem)
def get_customer(customer_id: int, user: CurrentUser, session: DbSession) -> CustomerItem:
    return _item(_get(session, customer_id, lock=False))


@router.patch("/{customer_id}", response_model=CustomerItem)
def update_customer(
    customer_id: int,
    body: CustomerUpdate,
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
) -> CustomerItem:
    customer = _get(session, customer_id, lock=True)
    changes = body.model_dump(include=body.model_fields_set)
    if not changes:
        return _item(customer)
    before = _state(customer)
    domains = changes.get("domains", before["domains"])
    emails = changes.get("emails", before["emails"])
    if "domains" in changes or "emails" in changes:
        _reject(
            changes.get("domains", []),
            changes.get("emails", []),
            _company_domains(session, settings),
        )
        _available(session, changes.get("domains", []), changes.get("emails", []), customer.id)
    if "name" in changes:
        _name_taken(session, changes["name"], customer.id)
        customer.name = changes["name"]
        customer.name_key = changes["name"].lower()
    if "key_customer" in changes:
        customer.key_customer = changes["key_customer"]
    if "domains" in changes:
        _replace_domains(customer, domains)
    if "emails" in changes:
        _replace_emails(customer, emails)
    customer.updated_at = datetime.now(UTC)
    try:
        session.flush()
    except IntegrityError as exc:
        raise _conflict_from(exc) from None
    record(
        session,
        actor_id=user.id,
        action="customer_updated",
        subject_type="customer",
        subject_id=customer.id,
        before=before,
        after=_state(customer),
    )
    session.commit()
    session.refresh(customer)
    logger.info("customer_changed", user_id=user.id, customer_id=customer.id)
    return _item(customer)


@router.delete("/{customer_id}", status_code=204)
def delete_customer(customer_id: int, user: AdminUser, session: DbSession) -> Response:
    customer = _get(session, customer_id, lock=True)
    before = _state(customer)
    session.delete(customer)
    record(
        session,
        actor_id=user.id,
        action="customer_deleted",
        subject_type="customer",
        subject_id=customer_id,
        before=before,
    )
    session.commit()
    logger.info("customer_deleted", user_id=user.id, customer_id=customer_id)
    return Response(status_code=204)
