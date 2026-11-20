"""Match a bounce to the digest delivery it is about and mark that delivery bounced.

Gmail's acceptance id does not mean the message arrived. A later delivery-status
notice quotes the original `Message-ID` or `X-Email-Digest-Agent` reference.
The reference names the digest; the hash inside the Message-ID names the recipient.
"""

import hashlib
import re

from sqlalchemy.orm import Session

from app.core.mail import DIGEST_HEADER
from app.models import Digest
from app.models.digest import Delivery
from app.models.enums import DeliveryStatus
from app.models.message import Message

_REF = re.compile(r"\bdigest-(\d+)-r(\d+)\b")
_HASH = re.compile(r"digest-(\d+)-r(\d+)\.([0-9a-f]{16})@", re.IGNORECASE)
_FINAL = re.compile(r"(?i)final-recipient:\s*(?:rfc822;)?\s*<?([^>\s,;]+)>?")
_ADDRESS = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+")
# A bounce quoting our own header must still be stored, or it can never be linked.
BOUNCE_LOCAL_PARTS = frozenset({"mailer-daemon", "postmaster"})


def is_bounce_sender(address: str | None) -> bool:
    return (address or "").partition("@")[0] in BOUNCE_LOCAL_PARTS


def link_bounce(session: Session, message: Message) -> int:
    """Mark every sent delivery this bounce identifies. Returns how many changed."""
    blob = _blob(message)
    refs = {(int(digest_id), int(revision)) for digest_id, revision in _REF.findall(blob)}
    if not refs:
        return 0
    hashes = {
        (int(digest_id), int(revision), token.lower())
        for digest_id, revision, token in _HASH.findall(blob)
    }
    failed = _failed_recipients(message, blob)
    changed = 0
    for digest_id, revision in refs:
        digest = session.get(Digest, digest_id)
        if digest is None or digest.revision != revision:
            continue
        sent = [row for row in digest.deliveries if row.status is DeliveryStatus.SENT]
        for delivery in _choose(sent, digest_id, revision, hashes, failed):
            delivery.status = DeliveryStatus.BOUNCED
            delivery.error_code = "bounced"
            delivery.error_detail = None
            changed += 1
    return changed


def _choose(
    sent: list[Delivery],
    digest_id: int,
    revision: int,
    hashes: set[tuple[int, int, str]],
    failed: set[str],
) -> list[Delivery]:
    tokens = {token for did, rev, token in hashes if did == digest_id and rev == revision}
    if tokens:
        return [row for row in sent if _recipient_token(row.recipient) in tokens]
    if failed:
        return [row for row in sent if row.recipient in failed]
    if len(sent) == 1:
        return sent
    return []


def _recipient_token(recipient: str) -> str:
    return hashlib.sha256(recipient.encode()).hexdigest()[:16]


def _failed_recipients(message: Message, blob: str) -> set[str]:
    found: set[str] = set()
    for value in message.headers.get("x-failed-recipients") or []:
        found.update(_ADDRESS.findall(value.lower()))
    for address in _FINAL.findall(blob):
        if "@" in address:
            found.add(address.lower())
    return found


def _blob(message: Message) -> str:
    parts = [
        message.in_reply_to or "",
        " ".join(message.reference_ids or []),
        message.body_text or "",
    ]
    for name in (DIGEST_HEADER.lower(), "x-failed-recipients"):
        parts.extend(message.headers.get(name) or [])
    raw = message.raw_source
    if raw:
        parts.append(raw.decode("utf-8", errors="replace"))
    return "\n".join(parts)
