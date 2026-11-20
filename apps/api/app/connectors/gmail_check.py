"""Checks to run before pointing the worker at a real mailbox.

The collector must be able to list and read mail and must not be able to send.
The sender must be able to send and must not be able to read. The digest header
has to survive on the message that is sent. An expired history id must fall
back to a message listing that can be stored twice without a second copy.
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx2
from sqlalchemy.orm import Session

from app.connectors.base import NormalizedMessage
from app.connectors.gmail_api import (
    GMAIL_READONLY_SCOPE,
    GMAIL_SEND_SCOPE,
    HistoryNotFound,
    HttpGmailClient,
    ServiceAccountAuthorizer,
    load_service_account,
)
from app.connectors.gmail_source import normalized_gmail_message
from app.core.config import Settings
from app.core.mail import DIGEST_HEADER
from app.delivery.base import OutgoingEmail, build_mime
from app.pipeline.ingest import ingest_messages

_API = "https://gmail.googleapis.com/gmail/v1/users/me"
CHECKLIST = """\
Real mailbox checklist:
- collector mailbox, joined to each Google Group with delivery set to each email
- sender mailbox, separate from the collector when possible
- company domains that count as internal replies
- group address and List-Id for every group to summarize
- service account with domain-wide delegation, or OAuth refresh tokens
- collector scope https://www.googleapis.com/auth/gmail.readonly only
- sender scope https://www.googleapis.com/auth/gmail.send only
- Google sign-in client id, secret and redirect URI
- allow list of console users, added before they can sign in
"""


class ProbeDenied(Exception):
    """The mailbox correctly refused this call."""


class ProbeError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    ok: bool
    detail: str


def probe_email() -> OutgoingEmail:
    """A tiny digest used only to prove the sender can send and the header is present."""
    return OutgoingEmail(
        reference="gmail-check",
        sender="digest-agent@example.com",
        recipient="digest-agent@example.com",
        subject="Email digest connectivity check",
        text="Connectivity check.",
        html="<p>Connectivity check.</p>",
    )


def probe_raw(email: OutgoingEmail | None = None) -> bytes:
    from datetime import UTC, datetime

    return build_mime(email or probe_email(), sent_at=datetime.now(UTC)).as_bytes()


def header_is_visible(raw: bytes) -> Check:
    parsed = normalized_from_raw(raw)
    values = parsed.headers.get(DIGEST_HEADER.lower(), ())
    ok = "gmail-check" in values
    return Check("digest_header", ok, "visible" if ok else "missing")


def normalized_from_raw(raw: bytes) -> NormalizedMessage:
    from app.connectors.mime import parse_message

    return parse_message(raw, source_ref="gmail-check")


def permission_checks(collector: object, sender: object, raw: bytes) -> list[Check]:
    """Collector reads and cannot send. Sender sends and cannot read."""
    return [
        _allowed(lambda: collector.list_messages(), "collector_list"),
        _allowed(lambda: collector.read_message(), "collector_read"),
        _denied(lambda: collector.send(raw), "collector_cannot_send"),
        _allowed(lambda: sender.send(raw), "sender_send"),
        _denied(lambda: sender.read_message(), "sender_cannot_read"),
        header_is_visible(raw),
    ]


def expired_history_backfill(
    client: object,
    session: Session,
    *,
    digest_sender: str,
    history_id: str = "1",
) -> Check:
    """List after a forced expired history id, then store the page twice."""
    try:
        client.list_history(history_id, None)
    except HistoryNotFound:
        pass
    else:
        return Check("expired_history", False, "history id was still accepted")
    page = client.list_messages("newer_than:2d", None)
    fetched = []
    for message_id in page.message_ids:
        item = client.get_message(message_id)
        if item is not None:
            fetched.append(normalized_gmail_message(item))
    if len({message.gmail.message_id for message in fetched if message.gmail}) != len(fetched):
        return Check("expired_history", False, "backfill listed the same message twice")
    first = ingest_messages(session, fetched, digest_sender=digest_sender)
    second = ingest_messages(session, fetched, digest_sender=digest_sender)
    if second.stored != 0:
        return Check("expired_history", False, f"stored {second.stored} duplicates")
    return Check("expired_history", True, f"backfilled {first.stored}, duplicates 0")


def _allowed(call: Callable[[], object], name: str) -> Check:
    try:
        call()
    except ProbeDenied:
        return Check(name, False, "denied")
    except ProbeError as exc:
        return Check(name, False, exc.code)
    return Check(name, True, "ok")


def _denied(call: Callable[[], object], name: str) -> Check:
    try:
        call()
    except ProbeDenied:
        return Check(name, True, "denied")
    except ProbeError as exc:
        return Check(name, False, exc.code)
    return Check(name, False, "allowed")


class HttpMailboxProbe:
    """One Gmail identity. Send and read are separate calls so a test can see which ran."""

    def __init__(self, http: httpx2.Client, authorization: Callable[[], str]) -> None:
        self._http = http
        self._authorization = authorization

    def list_messages(self) -> None:
        self._expect({"GET"}, "/messages", params={"maxResults": "1"}, read=True)

    def read_message(self) -> None:
        status = self._status("GET", "/messages/probe-missing", params={"format": "metadata"})
        if status == 403:
            raise ProbeDenied()
        if status not in {200, 404}:
            raise ProbeError(str(status))

    def send(self, raw: bytes) -> str:
        import base64

        encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        status, payload = self._json("POST", "/messages/send", json={"raw": encoded})
        if status == 403:
            raise ProbeDenied()
        if status >= 400:
            raise ProbeError(str(status))
        message_id = payload.get("id") if isinstance(payload, dict) else None
        return message_id if isinstance(message_id, str) and message_id else "sent"

    def _expect(self, methods: set[str], path: str, **kwargs: object) -> None:
        status = self._status("GET", path, params=kwargs.get("params"))
        if status == 403:
            raise ProbeDenied()
        if status >= 400:
            raise ProbeError(str(status))

    def _status(self, method: str, path: str, params: object = None) -> int:
        try:
            response = self._http.request(
                method,
                _API + path,
                params=params,
                headers={"Authorization": self._authorization()},
                timeout=30,
            )
        except httpx2.HTTPError as exc:
            raise ProbeError("unavailable") from exc
        return response.status_code

    def _json(self, method: str, path: str, json: dict[str, str]) -> tuple[int, object]:
        try:
            response = self._http.request(
                method,
                _API + path,
                json=json,
                headers={"Authorization": self._authorization()},
                timeout=30,
            )
        except httpx2.HTTPError as exc:
            raise ProbeError("unavailable") from exc
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return response.status_code, payload


def open_identity(
    settings: Settings, session_factory: object, purpose: str
) -> tuple[httpx2.Client, Callable[[], str]]:
    """The bearer token for the collector or the sender. Raises ValueError when unset."""
    scope = GMAIL_READONLY_SCOPE if purpose == "collector" else GMAIL_SEND_SCOPE
    subject = (
        settings.gmail_collector_user if purpose == "collector" else settings.gmail_sender_user
    )
    http = httpx2.Client(timeout=30)
    if settings.gmail_auth == "oauth":
        from app.connectors.oauth_tokens import RefreshTokenAuthorizer

        authorizer = RefreshTokenAuthorizer(session_factory, settings, purpose, http)
    else:
        if settings.google_service_account_file is None or not subject:
            http.close()
            raise ValueError(f"gmail {purpose} account is not configured")
        info = load_service_account(settings.google_service_account_file)
        authorizer = ServiceAccountAuthorizer(info, subject, http, scope=scope)
    return http, authorizer.authorization


class _CallableAuth:
    def __init__(self, authorization: Callable[[], str]) -> None:
        self._authorization = authorization

    def authorization(self) -> str:
        return self._authorization()


def run_configured_checks(
    settings: Settings, session_factory: object, session: Session
) -> list[Check]:
    """The live checks. Raises ValueError when Gmail is not the configured mailbox."""
    if settings.mail_source != "gmail" or settings.email_sender != "gmail":
        raise ValueError("MAIL_SOURCE=gmail and EMAIL_SENDER=gmail are required")
    collector_http, collector_auth = open_identity(settings, session_factory, "collector")
    sender_http, sender_auth = open_identity(settings, session_factory, "sender")
    try:
        raw = probe_raw()
        checks = permission_checks(
            HttpMailboxProbe(collector_http, collector_auth),
            HttpMailboxProbe(sender_http, sender_auth),
            raw,
        )
        client = HttpGmailClient(collector_http, _CallableAuth(collector_auth))
        checks.append(
            expired_history_backfill(client, session, digest_sender=settings.digest_sender)
        )
        return checks
    finally:
        collector_http.close()
        sender_http.close()
