"""Customer master data.

Saving a name, domain or mailbox does not classify mail and does not move threads that
already have an assignment. Historical threads change only through the reassignment
endpoints, after a preview. Both roles can read. Only an admin can change rows.
"""

from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.access import load_access
from app.admin.auth import AdminUser, AppSettings, CurrentUser, DbSession
from app.admin.common import NOT_NULL, Domain, Email, Name, conflict, unique
from app.core.config import Settings
from app.core.console_settings import load_company_domains, load_console_settings
from app.core.errors import AppError, ErrorCode
from app.customers.assign import apply, load_rules, preview, with_customer
from app.customers.rules import domain_problem, email_problem
from app.learning.audit import record
from app.models import Customer, CustomerDomain, CustomerEmail, Thread
from app.models.enums import AssignmentSource
from app.models.recipient_rule import recipient_rule_customer

logger = structlog.get_logger(__name__)

MAX_RULES = 50
Domains = Annotated[list[Domain], Field(max_length=MAX_RULES), AfterValidator(unique)]
Emails = Annotated[list[Email], Field(max_length=MAX_RULES), AfterValidator(unique)]

# Stands for the customer of a creation preview. Stored ids start at 1.
_UNSAVED = 0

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


class CustomerRef(BaseModel):
    id: int
    name: str


class AssignmentState(BaseModel):
    customer: CustomerRef | None
    source: AssignmentSource | None
    conflict: bool
    candidates: list[CustomerRef]


class AffectedThread(BaseModel):
    id: int
    subject: str | None
    before: AssignmentState
    after: AssignmentState


class RuleProposal(BaseModel):
    """Domains and mailboxes left out stay as stored. Nothing is saved by a preview."""

    model_config = ConfigDict(extra="forbid")

    domains: Domains | None = None
    emails: Emails | None = None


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


def _resulting_rules(customer: Customer, body: RuleProposal) -> tuple[list[str], list[str]]:
    """Domains and mailboxes after applying only the fields present on `body`."""
    current = _state(customer)
    fields = body.model_fields_set
    domains = (
        body.domains if "domains" in fields and body.domains is not None else current["domains"]
    )
    emails = body.emails if "emails" in fields and body.emails is not None else current["emails"]
    return domains, emails


def _check_rules(
    session: Session, settings: Settings, customer_id: int, domains: list[str], emails: list[str]
) -> None:
    _reject(domains, emails, _company_domains(session, settings))
    _available(session, domains, emails, customer_id)


def _affected(
    session: Session, changes: list[Any], unsaved: dict[int, str] | None = None
) -> list[AffectedThread]:
    """`unsaved` names customers that are only proposed, by their placeholder id."""
    ids: set[int] = set()
    for change in changes:
        for decision in (change.before, change.after):
            if decision.customer_id is not None:
                ids.add(decision.customer_id)
            ids.update(decision.candidates)
    names = dict(unsaved or {})
    if ids:
        rows = session.execute(select(Customer.id, Customer.name).where(Customer.id.in_(ids)))
        names.update(rows.all())

    def state(decision: Any) -> AssignmentState:
        customer = None
        if decision.customer_id is not None and decision.customer_id in names:
            customer = CustomerRef(id=decision.customer_id, name=names[decision.customer_id])
        return AssignmentState(
            customer=customer,
            source=decision.source,
            conflict=decision.conflict,
            candidates=[
                CustomerRef(id=customer_id, name=names[customer_id])
                for customer_id in decision.candidates
                if customer_id in names
            ],
        )

    return [
        AffectedThread(
            id=change.thread_id,
            subject=change.subject,
            before=state(change.before),
            after=state(change.after),
        )
        for change in changes
    ]


router = APIRouter(prefix="/api/customers")


@router.get("", response_model=list[CustomerItem])
def list_customers(user: CurrentUser, session: DbSession) -> list[CustomerItem]:
    rows = list(
        session.scalars(
            select(Customer)
            .options(selectinload(Customer.domains), selectinload(Customer.emails))
            .order_by(Customer.name_key, Customer.id)
        )
    )
    access = load_access(session, user)
    if access.customer_ids is not None:
        rows = [row for row in rows if row.id in access.customer_ids]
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


@router.post("/reassignment-preview", response_model=list[AffectedThread])
def preview_new_customer(
    body: CustomerCreate, user: AdminUser, session: DbSession, settings: AppSettings
) -> list[AffectedThread]:
    """Threads a customer not created yet would change. It shows with id 0; nothing is saved."""
    _reject(body.domains, body.emails, _company_domains(session, settings))
    _name_taken(session, body.name, None)
    _available(session, body.domains, body.emails, None)
    rules = with_customer(load_rules(session), _UNSAVED, body.domains, body.emails)
    return _affected(session, preview(session, _UNSAVED, rules), {_UNSAVED: body.name})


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


@router.post("/{customer_id}/reassignment-preview", response_model=list[AffectedThread])
def preview_reassignment(
    customer_id: int, body: RuleProposal, user: AdminUser, session: DbSession, settings: AppSettings
) -> list[AffectedThread]:
    """Threads whose stored customer would change. The proposal is not saved."""
    customer = _get(session, customer_id, lock=False)
    domains, emails = _resulting_rules(customer, body)
    if body.model_fields_set:
        _check_rules(session, settings, customer.id, domains, emails)
    rules = with_customer(load_rules(session), customer.id, domains, emails)
    return _affected(session, preview(session, customer.id, rules))


@router.post("/{customer_id}/reassignment", response_model=list[AffectedThread])
def confirm_reassignment(
    customer_id: int, body: RuleProposal, user: AdminUser, session: DbSession, settings: AppSettings
) -> list[AffectedThread]:
    """Save the proposal, then move the threads the preview listed. Manual choices stay."""
    customer = _get(session, customer_id, lock=True)
    domains, emails = _resulting_rules(customer, body)
    if body.model_fields_set:
        before = _state(customer)
        _check_rules(session, settings, customer.id, domains, emails)
        if "domains" in body.model_fields_set:
            _replace_domains(customer, domains)
        if "emails" in body.model_fields_set:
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
    changes = preview(session, customer.id, load_rules(session))
    apply(session, changes)
    record(
        session,
        actor_id=user.id,
        action="customer_reassigned",
        subject_type="customer",
        subject_id=customer.id,
        after={"threads": [change.thread_id for change in changes]},
    )
    session.commit()
    logger.info(
        "customer_reassigned", user_id=user.id, customer_id=customer.id, threads=len(changes)
    )
    return _affected(session, changes)


@router.delete("/{customer_id}", status_code=204)
def delete_customer(customer_id: int, user: AdminUser, session: DbSession) -> Response:
    customer = _get(session, customer_id, lock=True)
    linked = session.scalar(select(Thread.id).where(Thread.customer_id == customer.id).limit(1))
    if linked is not None:
        raise conflict("customer_has_threads")
    ruled = session.scalar(
        select(recipient_rule_customer.c.recipient_rule_id)
        .where(recipient_rule_customer.c.customer_id == customer.id)
        .limit(1)
    )
    if ruled is not None:
        raise conflict("customer_has_rules")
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
