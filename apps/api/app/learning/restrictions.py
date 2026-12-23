"""Mail that must stay with a person: no external model, training or evaluation cases."""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models import ContentRestriction, Thread


@dataclass(slots=True)
class Restrictions:
    threads: set[str] = field(default_factory=set)
    senders: set[str] = field(default_factory=set)
    domains: set[str] = field(default_factory=set)
    groups: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, session: Session) -> "Restrictions":
        rules = Restrictions()
        for row in session.scalars(select(ContentRestriction)):
            bucket = {
                "thread": rules.threads,
                "sender": rules.senders,
                "domain": rules.domains,
                "group": rules.groups,
            }[row.target]
            bucket.add(row.value)
        return rules

    def blocks(self, thread: Thread) -> bool:
        if not (self.threads or self.senders or self.domains or self.groups):
            return False
        if str(thread.id) in self.threads:
            return True
        messages = list(thread.messages)
        if self.groups and messages:
            # Group links are loaded with the messages when the caller selected them.
            for message in messages:
                for link in message.group_links:
                    if str(link.mail_group_id) in self.groups:
                        return True
        for message in messages:
            address = (message.from_address or "").lower()
            if address and address in self.senders:
                return True
            domain = address.rpartition("@")[2]
            if domain and domain in self.domains:
                return True
        return False


def ensure_allowed(session: Session, thread_id: int) -> None:
    """Refuse training and evaluation use of a restricted thread."""
    thread = session.get(Thread, thread_id)
    if thread is None or not Restrictions.load(session).blocks(thread):
        return
    raise AppError(ErrorCode.CONFLICT, 409, [{"code": "content_restricted"}])
