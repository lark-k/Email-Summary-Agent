"""The message a forward sends: original sender, time, subject, body and files.

The system address is the sender. The original From is written in the body and is
not used as the From header. A refusal stays a refusal; this module has no summary.
"""

import html
from dataclasses import dataclass
from datetime import UTC

from app.delivery.base import OutgoingAttachment
from app.forwarding.original import ForwardError, ForwardRefusal, prepare_forward
from app.models import Message, Thread


@dataclass(frozen=True, slots=True)
class ComposedForward:
    subject: str
    text: str
    html: str
    attachments: tuple[OutgoingAttachment, ...]


def compose_forward(messages: list[Message], thread: Thread, *, max_bytes: int) -> ComposedForward:
    """Build one forward from `messages` in the order given, or raise `ForwardError`."""
    originals = [prepare_forward(message, max_bytes=max_bytes) for message in messages]
    if sum(len(item.raw) for item in originals) > max_bytes:
        raise ForwardError(ForwardRefusal.TOO_LARGE)
    text = "\n".join(_block(message) for message in messages).rstrip() + "\n"
    files = tuple(
        OutgoingAttachment(
            filename=item.filename,
            content_type=item.content_type or "application/octet-stream",
            content=item.content,
        )
        for original in originals
        for item in original.attachments
    )
    return ComposedForward(
        subject=_subject(thread, messages),
        text=text,
        html=f"<pre>{html.escape(text)}</pre>",
        attachments=files,
    )


def _block(message: Message) -> str:
    when = message.sent_at or message.internal_date
    stamp = when.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    body = message.body_text if message.body_text else (message.body_html or "")
    return (
        "---------- Forwarded message ----------\n"
        f"From: {_who(message)}\n"
        f"Date: {stamp}\n"
        f"Subject: {message.subject or ''}\n"
        "\n"
        f"{body}\n"
    )


def _who(message: Message) -> str:
    if message.from_name and message.from_address:
        return f"{message.from_name} <{message.from_address}>"
    return message.from_address or message.from_name or ""


def _subject(thread: Thread, messages: list[Message]) -> str:
    if len(messages) == 1 and messages[0].subject:
        return messages[0].subject
    if thread.subject:
        return thread.subject
    for message in messages:
        if message.subject:
            return message.subject
    return "Forwarded message"
