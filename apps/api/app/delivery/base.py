"""The `EmailSender` interface and the message every sender delivers."""

import hashlib
import re
from abc import ABC, abstractmethod
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.mail import DIGEST_HEADER

DISPLAY_NAME = "Email Summary Agent"
_ADDRESS = re.compile(r"[^@\s<>,;:\"'()\[\]\\]+@[^@\s<>,;:\"'()\[\]\\]+")


class OutgoingAttachment(BaseModel):
    """A file hung on an outgoing message. Digests leave this empty."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    filename: str = Field(min_length=1)
    content_type: str = "application/octet-stream"
    content: bytes


class OutgoingEmail(BaseModel):
    """One message for one recipient, the unit a delivery row tracks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Stable for the delivery, e.g. `digest-12-r1`; sent as the `X-Email-Digest-Agent`
    # value so a bounce can be traced back.
    reference: str = Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")
    sender: str
    recipient: str
    subject: str
    html: str
    text: str
    attachments: tuple[OutgoingAttachment, ...] = ()

    @field_validator("sender", "recipient")
    @classmethod
    def _check_address(cls, value: str) -> str:
        address = value.strip().lower()
        if not _ADDRESS.fullmatch(address):
            raise ValueError(f"not a single email address: {value!r}")
        return address

    @field_validator("subject")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())

    @property
    def message_id(self) -> str:
        """The same for every attempt of a delivery, different for each recipient."""
        digest = hashlib.sha256(self.recipient.encode()).hexdigest()[:16]
        return f"<{self.reference}.{digest}@{self.sender.partition('@')[2]}>"


class SendResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Gmail message id, or the outbox file. Acceptance, not arrival in the inbox.
    provider_message_id: str = Field(min_length=1)


class SendError(Exception):
    """The message was not handed over. `code` is stored on the delivery."""

    def __init__(self, code: str, detail: str = "", *, retryable: bool = True) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.retryable = retryable


class EmailSender(ABC):
    """Where digests go. Every implementation sends the same MIME message."""

    kind: ClassVar[str]

    @abstractmethod
    def send(self, email: OutgoingEmail) -> SendResult:
        """Hand one message over, or raise `SendError`."""

    def close(self) -> None:  # noqa: B027
        """Release connections; senders without any have nothing to do."""


def build_mime(email: OutgoingEmail, *, sent_at: datetime) -> EmailMessage:
    """Plain text and HTML alternatives, marked so the system never ingests its own digest."""
    message = EmailMessage(policy=SMTP)
    message["From"] = Address(DISPLAY_NAME, addr_spec=email.sender)
    message["To"] = email.recipient
    message["Subject"] = email.subject
    message["Date"] = format_datetime(sent_at)
    message["Message-ID"] = email.message_id
    message[DIGEST_HEADER] = email.reference
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    for item in email.attachments:
        maintype, _, subtype = _media_type(item.content_type)
        message.add_attachment(
            item.content, maintype=maintype, subtype=subtype, filename=item.filename
        )
    return message


def _media_type(value: str) -> tuple[str, str, str]:
    raw = value.split(";", 1)[0].strip().lower() or "application/octet-stream"
    if "/" not in raw:
        raw = "application/octet-stream"
    maintype, subtype = raw.split("/", 1)
    return maintype, "/", subtype or "octet-stream"
