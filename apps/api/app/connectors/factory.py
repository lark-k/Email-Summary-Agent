"""Pick the `MailSource` implementation from `MAIL_SOURCE`."""

from app.connectors.base import MailSource
from app.connectors.file_source import FileSource
from app.core.config import Settings


def create_mail_source(settings: Settings) -> MailSource:
    """The source the worker syncs from; without `MAIL_IMPORT_DIR` a file source is empty."""
    if settings.mail_source == "file":
        return FileSource([settings.mail_import_dir] if settings.mail_import_dir else [])
    raise ValueError("MAIL_SOURCE=gmail is not available yet; use MAIL_SOURCE=file")
