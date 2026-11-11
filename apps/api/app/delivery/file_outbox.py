"""`FileOutbox`: write digests to a local directory instead of sending them."""

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.delivery.base import EmailSender, OutgoingEmail, SendError, SendResult, build_mime

WRITE_FAILED = "outbox_write_failed"
_UNSAFE = re.compile(r"[^a-z0-9@._+-]")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class FileOutbox(EmailSender):
    """Writes `<reference>--<recipient>.eml`, and the HTML part as `.html` for a browser.

    Sending a delivery again overwrites its files, so a retry never leaves a second copy.
    The `.eml` is written last; when it exists, the message is complete.
    """

    kind = "file"

    def __init__(self, directory: Path, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self.directory = directory
        self.clock = clock

    def send(self, email: OutgoingEmail) -> SendResult:
        stem = f"{email.reference}--{_UNSAFE.sub('_', email.recipient)}"
        eml = self.directory / f"{stem}.eml"
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            _write(self.directory / f"{stem}.html", email.html.encode("utf-8"))
            _write(eml, build_mime(email, sent_at=self.clock()).as_bytes())
        except OSError as exc:
            raise SendError(WRITE_FAILED, f"{type(exc).__name__}: {exc}") from exc
        return SendResult(provider_message_id=eml.resolve().as_posix())


def _write(path: Path, data: bytes) -> None:
    """Replace `path` in one step, so readers never see a partial file."""
    partial = path.with_name(path.name + ".partial")
    try:
        partial.write_bytes(data)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
