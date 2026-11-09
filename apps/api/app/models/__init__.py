"""Table definitions. Import every model module here so Alembic sees all tables."""

from app.models.base import Base
from app.models.classification import Classification
from app.models.exclusion import Exclusion
from app.models.mail_group import MailGroup, MessageGroup, in_unknown_group
from app.models.message import Message
from app.models.thread import Thread

__all__ = [
    "Base",
    "Classification",
    "Exclusion",
    "MailGroup",
    "Message",
    "MessageGroup",
    "Thread",
    "in_unknown_group",
]
