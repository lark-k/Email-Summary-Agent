"""Pick the `EmailSender` implementation from `EMAIL_SENDER`."""

from app.core.config import Settings
from app.delivery.base import EmailSender
from app.delivery.file_outbox import FileOutbox


def create_email_sender(settings: Settings) -> EmailSender:
    if settings.email_sender == "file":
        return FileOutbox(settings.outbox_dir)
    raise ValueError("EMAIL_SENDER=gmail is not available yet; use EMAIL_SENDER=file")
