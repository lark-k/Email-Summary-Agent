"""`GmailSender`: hand a digest to the sender mailbox with `gmail.send` only.

Success means the Gmail API accepted the message. The returned id is stored on
the delivery; it is not a claim that the recipient's inbox has it. A later bounce
is matched separately and moves that delivery to `bounced`.
"""

import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx2
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.gmail_api import (
    GMAIL_SEND_SCOPE,
    GmailSyncError,
    ServiceAccountAuthorizer,
    _reason,
    load_service_account,
)
from app.core.config import Settings
from app.delivery.base import EmailSender, OutgoingEmail, SendError, SendResult, build_mime

_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
_TIMEOUT = 30.0
_RETRYABLE = frozenset({408, 429, 500, 502, 503, 504})


def _utcnow() -> datetime:
    return datetime.now(UTC)


class GmailSender(EmailSender):
    """Sends the same MIME message as the local outbox, through the sender mailbox."""

    kind = "gmail"

    def __init__(
        self,
        http: httpx2.Client,
        authorizer: ServiceAccountAuthorizer,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if authorizer.scopes != (GMAIL_SEND_SCOPE,):
            raise ValueError("GmailSender requires the gmail.send scope")
        self._http = http
        self._authorizer = authorizer
        self.clock = clock or _utcnow

    def close(self) -> None:
        self._http.close()

    def send(self, email: OutgoingEmail) -> SendResult:
        raw = build_mime(email, sent_at=self.clock()).as_bytes()
        encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        try:
            authorization = self._authorizer.authorization()
        except GmailSyncError as exc:
            raise SendError(exc.code, retryable=exc.code != "unauthorized") from None
        try:
            response = self._http.post(
                _SEND_URL,
                headers={"Authorization": authorization},
                json={"raw": encoded},
                timeout=_TIMEOUT,
            )
        except httpx2.HTTPError:
            raise SendError("unavailable") from None
        if response.status_code >= 400:
            raise SendError(_reason(response), retryable=response.status_code in _RETRYABLE)
        try:
            payload = response.json()
        except json.JSONDecodeError:
            raise SendError("invalid_response", retryable=False) from None
        message_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(message_id, str) or not message_id:
            raise SendError("invalid_response", retryable=False)
        return SendResult(provider_message_id=message_id)


def open_gmail_sender(
    settings: Settings, session_factory: sessionmaker[Session] | None = None
) -> GmailSender:
    """The sender mailbox. Raises ValueError when the Gmail settings are incomplete."""
    if settings.gmail_auth == "oauth":
        from app.connectors.oauth_tokens import RefreshTokenAuthorizer

        if session_factory is None:
            raise ValueError("EMAIL_SENDER=gmail with GMAIL_AUTH=oauth needs a database session")
        http = httpx2.Client(timeout=_TIMEOUT)
        try:
            authorizer = RefreshTokenAuthorizer(session_factory, settings, "sender", http)
        except ValueError:
            http.close()
            raise
        return GmailSender(http, authorizer)
    if settings.google_service_account_file is None:
        raise ValueError("EMAIL_SENDER=gmail needs GOOGLE_SERVICE_ACCOUNT_FILE")
    if not settings.gmail_sender_user:
        raise ValueError("EMAIL_SENDER=gmail needs GMAIL_SENDER_USER")
    info = load_service_account(settings.google_service_account_file)
    http = httpx2.Client(timeout=_TIMEOUT)
    try:
        authorizer = ServiceAccountAuthorizer(
            info, settings.gmail_sender_user, http, scope=GMAIL_SEND_SCOPE
        )
    except (ValueError, KeyError, TypeError) as exc:
        http.close()
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_FILE is not a service account key") from exc
    return GmailSender(http, authorizer)
