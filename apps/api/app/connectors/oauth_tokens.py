"""Encrypted Gmail OAuth refresh tokens, one for the collector and one for the sender.

A refresh that fails, or that comes back with a different scope, is a connection
fault. The caller does not switch to a wider scope.
"""

from dataclasses import dataclass

import httpx2
from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.gmail_api import GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE, GmailSyncError
from app.core.config import Settings
from app.core.db import session_scope
from app.models.gmail_oauth import GmailOAuthToken

_TOKEN_URL = "https://oauth2.googleapis.com/token"
_PURPOSES = {"collector": GMAIL_READONLY_SCOPE, "sender": GMAIL_SEND_SCOPE}


@dataclass(frozen=True, slots=True)
class AccessToken:
    token: str
    scopes: frozenset[str]


def expected_scope(purpose: str) -> str:
    try:
        return _PURPOSES[purpose]
    except KeyError:
        raise ValueError(f"unknown gmail oauth purpose: {purpose}") from None


def encrypt_refresh_token(key: str, token: str) -> bytes:
    try:
        return Fernet(key.encode()).encrypt(token.encode())
    except (ValueError, TypeError) as exc:
        raise ValueError("GOOGLE_TOKEN_KEY is not a Fernet key") from exc


def decrypt_refresh_token(key: str, ciphertext: bytes) -> str:
    try:
        return Fernet(key.encode()).decrypt(ciphertext).decode()
    except (InvalidToken, ValueError, TypeError) as exc:
        raise GmailSyncError("unauthorized") from exc


def save_refresh_token(session: Session, purpose: str, token: str, *, key: str) -> None:
    """Replace the stored refresh token for `purpose`. The plaintext is not kept."""
    scope = expected_scope(purpose)
    ciphertext = encrypt_refresh_token(key, token)
    row = session.scalar(select(GmailOAuthToken).where(GmailOAuthToken.purpose == purpose))
    if row is None:
        session.add(GmailOAuthToken(purpose=purpose, ciphertext=ciphertext, scope=scope))
    else:
        row.ciphertext = ciphertext
        row.scope = scope


class RefreshTokenAuthorizer:
    """A bearer token from the encrypted refresh token of one mailbox."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        purpose: str,
        http: httpx2.Client,
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.purpose = purpose
        self.scopes = (expected_scope(purpose),)
        self._http = http
        if not _secret(settings.google_client_id) or not _secret(settings.google_client_secret):
            raise ValueError("GMAIL_AUTH=oauth needs GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET")
        if not _secret(settings.google_token_key):
            raise ValueError("GMAIL_AUTH=oauth needs GOOGLE_TOKEN_KEY")
        with session_scope(factory) as session:
            if (
                session.scalar(select(GmailOAuthToken.id).where(GmailOAuthToken.purpose == purpose))
                is None
            ):
                raise ValueError(f"GMAIL_AUTH=oauth needs a stored {purpose} refresh token")

    def authorization(self) -> str:
        with session_scope(self.factory) as session:
            row = session.scalar(
                select(GmailOAuthToken).where(GmailOAuthToken.purpose == self.purpose)
            )
            if row is None or row.scope != self.scopes[0]:
                raise GmailSyncError("unauthorized")
            refresh = decrypt_refresh_token(_secret(self.settings.google_token_key), row.ciphertext)
        access = refresh_access_token(
            self._http,
            refresh_token=refresh,
            client_id=_secret(self.settings.google_client_id),
            client_secret=_secret(self.settings.google_client_secret),
        )
        if access.scopes and access.scopes != frozenset(self.scopes):
            raise GmailSyncError("unauthorized")
        return f"Bearer {access.token}"


def _secret(value: str | SecretStr | None) -> str:
    if value is None:
        return ""
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return value


def refresh_access_token(
    http: httpx2.Client, *, refresh_token: str, client_id: str, client_secret: str
) -> AccessToken:
    try:
        response = http.post(
            _TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=30,
        )
    except httpx2.HTTPError:
        raise GmailSyncError("unavailable") from None
    if response.status_code >= 400:
        raise GmailSyncError(
            "unauthorized" if response.status_code in {400, 401} else "unavailable"
        )
    try:
        payload = response.json()
    except ValueError:
        raise GmailSyncError("unavailable") from None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise GmailSyncError("unavailable")
    scope = payload.get("scope") if isinstance(payload, dict) else None
    scopes = frozenset(scope.split()) if isinstance(scope, str) and scope else frozenset()
    return AccessToken(token, scopes)
