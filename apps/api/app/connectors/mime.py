"""Parse raw RFC 5322 bytes into a `NormalizedMessage`.

Header and body decoding is tolerant: wrong or missing charsets fall back to UTF-8 and
GB18030, and undecodable bytes are replaced instead of failing the message.
"""

import codecs
import re
from datetime import UTC, datetime
from email import policy
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime

from app.connectors.base import MailAttachment, NormalizedMessage
from app.core.mail import DIGEST_HEADER
from app.models.enums import MessageSource

# Headers the grouping and filtering rules read; everything else is dropped.
KEPT_HEADERS = (
    "list-id",
    "list-unsubscribe",
    "list-unsubscribe-post",
    "precedence",
    "auto-submitted",
    "x-auto-response-suppress",
    "x-autoreply",
    "x-autorespond",
    "content-type",
    "return-path",
    "reply-to",
    "x-failed-recipients",
    DIGEST_HEADER.lower(),
)

# Mail labelled with a narrow charset often uses characters from its superset.
_CHARSET_ALIASES = {
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "x-gbk": "gb18030",
    "cp936": "gb18030",
    "ks_c_5601-1987": "cp949",
}
_FALLBACK_CODECS = ("utf-8", "gb18030")
_FOLD = re.compile(r"\r?\n(?=[ \t])")
_WHITESPACE = re.compile(r"\s+")
_SURROGATES = re.compile(r"[\udc80-\udcff]")


class MessageParseError(ValueError):
    """The bytes cannot be turned into a usable message."""


def _codec(charset: str | None) -> str | None:
    if not charset:
        return None
    name = charset.strip().strip('"').lower()
    try:
        return codecs.lookup(_CHARSET_ALIASES.get(name, name)).name
    except LookupError:
        return None


def decode_bytes(data: bytes, charset: str | None = None) -> str:
    """Decode with the declared charset, then UTF-8 and GB18030, then with replacement."""
    candidates = list(dict.fromkeys(c for c in (_codec(charset), *_FALLBACK_CODECS) if c))
    for codec in candidates:
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            continue
    return data.decode(candidates[0], errors="replace")


def decode_header_value(raw: str) -> str:
    """Unfold and decode a raw header value, including RFC 2047 words and 8-bit bytes."""
    text = _FOLD.sub("", raw)
    if _SURROGATES.search(text):
        text = decode_bytes(text.encode("ascii", "surrogateescape"))
    try:
        parts = decode_header(text)
    except (HeaderParseError, ValueError):
        return _WHITESPACE.sub(" ", text).strip()
    decoded = "".join(_decode_header_part(part, charset) for part, charset in parts)
    # Garbage inside an encoded word can decode to nothing; keep the raw text instead.
    return _WHITESPACE.sub(" ", decoded or text).strip()


def _decode_header_part(part: str | bytes, charset: str | None) -> str:
    if isinstance(part, str):
        return part
    if charset is None:
        # `decode_header` returns unencoded runs as raw-unicode-escape bytes.
        return part.decode("raw-unicode-escape")
    return decode_bytes(part, charset)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(_FOLD.sub("", value))
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    # RFC 5322 `-0000` means UTC with unknown local offset.
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _received_date(values: list[str]) -> datetime | None:
    """Time the topmost `Received` hop accepted the message."""
    for value in values:
        if ";" in value:
            return _parse_date(value.rpartition(";")[2])
    return None


def _addresses(values: list[str]) -> list[tuple[str, str]]:
    pairs = getaddresses([_FOLD.sub("", v) for v in values])
    return [(decode_header_value(name), decode_header_value(addr)) for name, addr in pairs if addr]


def _text(part: EmailMessage | None) -> str | None:
    if part is None:
        return None
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return None
    return decode_bytes(payload, part.get_content_charset()).replace("\r\n", "\n")


def _attachments(msg: EmailMessage, body_parts: set[int]) -> tuple[MailAttachment, ...]:
    """Named parts, including inline images. A name without readable bytes stays empty."""
    found: list[MailAttachment] = []
    for part in msg.walk():
        if id(part) in body_parts or part.is_multipart():
            continue
        try:
            filename = part.get_filename()
        except (HeaderParseError, ValueError, LookupError):
            continue
        if not filename:
            continue
        payload = part.get_payload(decode=True)
        found.append(
            MailAttachment(
                filename=decode_header_value(filename),
                content_type=part.get_content_type(),
                content=payload if isinstance(payload, bytes) else None,
            )
        )
    return tuple(found)


def parse_message(data: bytes, *, source_ref: str) -> NormalizedMessage:
    """Build a normalized message from raw bytes of a local file."""
    if not data.strip():
        raise MessageParseError("empty message")
    msg = BytesParser(policy=policy.default).parsebytes(data)
    if not isinstance(msg, EmailMessage):
        raise MessageParseError("not an email message")

    raw: dict[str, list[str]] = {}
    for name, value in msg.raw_items():
        raw.setdefault(name.strip().lower(), []).append(value)

    def first(name: str) -> str | None:
        values = raw.get(name)
        return values[0] if values else None

    sent_at = _parse_date(first("date"))
    internal_date = sent_at or _received_date(raw.get("received", []))
    if internal_date is None:
        raise MessageParseError("no usable Date or Received header")

    senders = _addresses(raw.get("from", []))
    subject = first("subject")
    text_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    attachments = _attachments(msg, {id(p) for p in (text_part, html_part) if p is not None})

    return NormalizedMessage(
        source=MessageSource.FILE,
        source_ref=source_ref,
        rfc_message_id=first("message-id"),
        in_reply_to=first("in-reply-to"),
        reference_ids=" ".join(raw.get("references", [])),
        subject=decode_header_value(subject) if subject is not None else None,
        from_address=senders[0][1] if senders else None,
        from_name=(senders[0][0] or None) if senders else None,
        to_addresses=[addr for _, addr in _addresses(raw.get("to", []))],
        cc_addresses=[addr for _, addr in _addresses(raw.get("cc", []))],
        headers={
            name: [decode_header_value(v) for v in raw[name]]
            for name in KEPT_HEADERS
            if name in raw
        },
        sent_at=sent_at,
        internal_date=internal_date,
        body_text=_text(text_part),
        body_html=_text(html_part),
        attachment_names=tuple(item.filename for item in attachments),
        raw_source=data,
        attachments=attachments,
    )
