"""Pick the `MailSource` implementation from `MAIL_SOURCE`."""

from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import MailSource
from app.connectors.file_source import FileSource
from app.connectors.gmail_source import open_gmail_source
from app.core.config import Settings


def create_mail_source(
    settings: Settings, session_factory: sessionmaker[Session] | None = None
) -> MailSource:
    """The source the worker syncs from; without `MAIL_IMPORT_DIR` a file source is empty."""
    if settings.mail_source == "file":
        return FileSource([settings.mail_import_dir] if settings.mail_import_dir else [])
    if session_factory is None:
        raise ValueError("MAIL_SOURCE=gmail needs a database session")
    return open_gmail_source(settings, session_factory)
