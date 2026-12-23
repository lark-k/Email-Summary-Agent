from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppUser, Category, Classification, MailGroup, Message, Thread
from app.models.enums import Priority, UserRole
from app.pipeline.priority import BoostRules, prioritize_threads
from tests.test_classify import VALID, all_threads, prepare
from tests.test_digest_daily import set_default
from tests.test_threads import at, internal, msg, reply

ADMIN = "admin@example.com"
VIEWER = "viewer@example.com"

SALES = "sales@example.com"
SUPPORT = "support@example.com"
DAY = date(2026, 11, 2)
CATEGORY_BY_SUBJECT = {
    "Old quote": "quote_extend",
    "Quote": "quote_new",
    "Demo": "demo",
    "Inquiry": "inquiry",
    "Demo elsewhere": "demo",
}


def add_user(
    session: Session, email: str, role: UserRole = UserRole.VIEWER, **fields: object
) -> AppUser:
    user = AppUser(email=email, role=role, **fields)
    session.add(user)
    session.flush()
    return user


def sign_in(
    api: TestClient,
    session: Session,
    role: UserRole = UserRole.ADMIN,
    *,
    open_scope: bool | None = None,
) -> AppUser:
    """Add a user with `role` and sign the client in as them.

    A viewer receives one scope with no limits, so existing reads keep their mail.
    Pass `open_scope=False` when the test assigns its own scopes.
    """
    user = add_user(session, ADMIN if role == UserRole.ADMIN else VIEWER, role)
    if open_scope is None:
        open_scope = role == UserRole.VIEWER
    if open_scope:
        from app.models.scope import DepartmentScope

        scope = DepartmentScope(name=f"Open {user.id}", name_key=f"open-{user.id}")
        scope.members.append(user)
        session.add(scope)
        session.flush()
    response = api.post("/api/auth/login", json={"email": user.email})
    assert response.status_code == 200, response.text
    return user


def seed_threads(session: Session) -> dict[str, MailGroup]:
    """Mail of 1 and 2 November, classified and prioritized; returns the groups by address.

    On the 2nd: "Old quote" (started on the 1st) and "Quote" to sales, "Demo" to support,
    "Inquiry" to both, "Demo elsewhere" to no known group, plus an auto-reply to sales and a
    bounce to support. On the 1st: the start of "Old quote" and an auto-reply to sales.
    Quote is high, demo low, the rest medium; we answered "Quote".
    """
    groups = {
        SALES: MailGroup(address=SALES, name="Sales"),
        SUPPORT: MailGroup(address=SUPPORT, name="Support"),
    }
    session.add_all(groups.values())
    session.flush()
    prepare(
        session,
        msg("<o@x>", at(1, 9), subject="Old quote", to_addresses=[SALES]),
        msg("<a1@x>", at(1, 14), subject="Automatic reply: away", to_addresses=[SALES]),
        reply("<o2@x>", at(2, 8), "<o@x>", subject="Re: Old quote", to_addresses=[SALES]),
        msg("<q@x>", at(2, 9), subject="Quote", to_addresses=[SALES]),
        msg("<d@x>", at(2, 10), subject="Demo", to_addresses=[SUPPORT]),
        msg(
            "<i@x>",
            at(2, 11),
            subject="Inquiry",
            to_addresses=[SALES],
            body_text="Do you support SSO?\n\nOn Mon, Bob wrote:\n> earlier",
        ),
        reply("<i2@x>", at(2, 12), "<i@x>", subject="Re: Inquiry", to_addresses=[SUPPORT]),
        msg("<u@x>", at(2, 13), subject="Demo elsewhere", to_addresses=["other@partner.example"]),
        msg("<a@x>", at(2, 14), subject="Automatic reply: away", to_addresses=[SALES]),
        msg("<b@x>", at(2, 15), from_address="mailer-daemon@x.example", to_addresses=[SUPPORT]),
        internal("<q2@x>", at(2, 16), "<q@x>", subject="Re: Quote"),
    )
    # These API fixtures represent existing results from before workflow evidence
    # and snapshot attribution. New predictions are exercised in test_workflows.
    categories = {cat.code: cat.id for cat in session.scalars(select(Category))}
    fields = {key: value for key, value in VALID.items() if key != "category"}
    for thread in session.scalars(select(Thread).where(Thread.subject.in_(CATEGORY_BY_SUBJECT))):
        latest = next(
            m
            for m in reversed(thread.messages)
            if m.internal_date == thread.last_customer_message_at
        )
        thread.classification = Classification(
            classified_message_id=latest.id,
            category_id=categories[CATEGORY_BY_SUBJECT[thread.subject]],
            **fields,
        )
    set_default(session, "quote_new", Priority.HIGH)
    set_default(session, "demo", Priority.LOW)
    prioritize_threads(session, all_threads(session), rules=BoostRules())
    session.flush()
    return groups


def thread_of(session: Session, rfc_message_id: str) -> int:
    found = session.scalar(
        select(Message.thread_id).where(Message.rfc_message_id == rfc_message_id)
    )
    assert found is not None
    return found
