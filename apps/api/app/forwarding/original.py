"""Whether a stored message can be forwarded as itself.

The result is the raw message and the attachment bytes, or a refusal. A missing
original, a message over the size limit, or an attachment whose bytes were not
kept is a refusal. It is never replaced with the cleaned text or a summary.
Ads and system notifications are refused while they stay excluded.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.models import ORIGINAL_TOO_LARGE, Message
from app.models.enums import ExclusionKind

_NOT_FORWARDABLE = frozenset({ExclusionKind.MARKETING, ExclusionKind.SYSTEM_NOTIFICATION})


class ForwardRefusal(StrEnum):
    NOT_FORWARDABLE = "not_forwardable"
    TOO_LARGE = "too_large"
    ORIGINAL_MISSING = "original_missing"
    ATTACHMENT_UNAVAILABLE = "attachment_unavailable"


class ForwardError(Exception):
    """Forwarding this message has to stop. The code is the only payload."""

    def __init__(self, code: ForwardRefusal) -> None:
        self.code = code
        super().__init__(code.value)


@dataclass(frozen=True, slots=True)
class ForwardFile:
    filename: str
    content_type: str | None
    content: bytes


@dataclass(frozen=True, slots=True)
class ForwardOriginal:
    """The mail as received. There is no summary here."""

    raw: bytes
    attachments: tuple[ForwardFile, ...]


def prepare_forward(message: Message, *, max_bytes: int) -> ForwardOriginal:
    """The stored original, or `ForwardError` when it cannot be sent as itself."""
    exclusion = message.exclusion
    if exclusion is not None and exclusion.kind in _NOT_FORWARDABLE:
        raise ForwardError(ForwardRefusal.NOT_FORWARDABLE)
    if message.original_block == ORIGINAL_TOO_LARGE or (
        message.raw_source is not None and len(message.raw_source) > max_bytes
    ):
        raise ForwardError(ForwardRefusal.TOO_LARGE)
    if message.raw_source is None:
        raise ForwardError(ForwardRefusal.ORIGINAL_MISSING)
    files: list[ForwardFile] = []
    for item in message.original_attachments:
        if item.content is None:
            raise ForwardError(ForwardRefusal.ATTACHMENT_UNAVAILABLE)
        files.append(ForwardFile(item.filename, item.content_type, item.content))
    if len(files) != len(message.attachment_names):
        raise ForwardError(ForwardRefusal.ATTACHMENT_UNAVAILABLE)
    return ForwardOriginal(raw=message.raw_source, attachments=tuple(files))
