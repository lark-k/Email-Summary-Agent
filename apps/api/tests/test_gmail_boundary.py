"""Local header threading and Gmail threadId must describe the same conversations."""

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.connectors.base import GmailMetadata
from app.models import Message, Thread
from app.models.enums import MessageSource
from app.pipeline.ingest import ingest_messages
from app.pipeline.threads import assign_threads
from tests.test_threads import msg

FIXTURE = Path(__file__).parent / "fixtures" / "gmail" / "thread_boundary.json"
SENDER = "digest-agent@example.com"


def test_local_headers_and_gmail_thread_ids_share_a_boundary(db_session: Session) -> None:
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    domains = recorded["company_domains"]

    local = _boundary(db_session, [_local(item) for item in recorded["messages"]], domains)
    gmail = _boundary(db_session, [_gmail(item) for item in recorded["messages"]], domains)

    assert gmail == local
    assert {item[0] for item in local} == {
        frozenset(
            {
                "<quote-1@contoso.example>",
                "<quote-2@example.com>",
                "<quote-3@contoso.example>",
            }
        ),
        frozenset({"<trial-1@northwind.example>"}),
    }


def _boundary(session: Session, messages: list, domains: list[str]) -> set[tuple]:
    stored = ingest_messages(session, messages, digest_sender=SENDER)
    assign_threads(session, stored.message_ids, company_domains=domains)
    signature = _signature(session)
    session.execute(delete(Message))
    session.execute(delete(Thread))
    session.flush()
    return signature


def _signature(session: Session) -> set[tuple]:
    grouped: dict[int, list[Message]] = defaultdict(list)
    for message in session.scalars(select(Message)):
        assert message.thread_id is not None
        grouped[message.thread_id].append(message)
    found = set()
    for thread_id, members in grouped.items():
        thread = session.get_one(Thread, thread_id)
        found.add(
            (
                frozenset(member.rfc_message_id for member in members),
                tuple(sorted((member.rfc_message_id, member.sender_kind) for member in members)),
                thread.status,
            )
        )
    return found


def _local(item: dict) -> object:
    return msg(
        item["rfc_message_id"],
        datetime.fromisoformat(item["internal_date"]),
        from_address=item["from"],
        to_addresses=item["to"],
        subject=item["subject"],
        in_reply_to=item["in_reply_to"],
        reference_ids=item["references"],
        body_text="Sample",
    )


def _gmail(item: dict):
    local = _local(item)
    return local.model_copy(
        update={
            "source": MessageSource.GMAIL,
            "source_ref": item["gmail_message_id"],
            "gmail": GmailMetadata(
                message_id=item["gmail_message_id"],
                thread_id=item["gmail_thread_id"],
                history_id="100",
            ),
        }
    )
