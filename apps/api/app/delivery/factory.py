"""Pick the `EmailSender` implementation from `EMAIL_SENDER`."""

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.delivery.base import EmailSender
from app.delivery.file_outbox import FileOutbox
from app.delivery.gmail_sender import open_gmail_sender


def create_email_sender(
    settings: Settings, session_factory: sessionmaker[Session] | None = None
) -> EmailSender:
    if settings.email_sender == "file":
        return FileOutbox(settings.outbox_dir)
    return open_gmail_sender(settings, session_factory)
