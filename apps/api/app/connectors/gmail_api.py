"""Gmail REST calls for the collector mailbox.

The service account impersonates `GMAIL_COLLECTOR_USER` and requests
`gmail.readonly` only. Token refresh failure is a connection error; the client
never asks for a wider scope.
"""

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx2
from google.auth.transport import Request
from google.oauth2 import service_account

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
_ALLOWED_SCOPES = frozenset({GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE})
_API = "https://gmail.googleapis.com/gmail/v1/users/me"
_TIMEOUT = 30.0


class HistoryNotFound(Exception):
    """`history.list` rejected the stored historyId. The caller lists messages instead."""


class GmailSyncError(Exception):
    """A Gmail call failed. `code` is a short reason, never a response body."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class HistoryPage:
    history_id: str
    message_ids: tuple[str, ...]
    next_page_token: str | None


@dataclass(frozen=True, slots=True)
class MessagePage:
    message_ids: tuple[str, ...]
    next_page_token: str | None


@dataclass(frozen=True, slots=True)
class GmailFetched:
    message_id: str
    thread_id: str
    history_id: str | None
    label_ids: tuple[str, ...]
    internal_date: datetime
    raw: bytes


class Authorizer(Protocol):
    def authorization(self) -> str:
        """A `Bearer` token for the collector mailbox."""


class GmailMailbox(Protocol):
    def get_profile(self) -> str:
        """The mailbox historyId at this moment."""

    def list_history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
        """Added messages since `start_history_id`. Raises `HistoryNotFound` when it expired."""

    def list_messages(self, query: str, page_token: str | None) -> MessagePage:
        """Message ids matching a Gmail search query, one page at a time."""

    def get_message(self, message_id: str) -> GmailFetched | None:
        """The raw message, or None when Gmail no longer has it."""


class _TokenResponse:
    def __init__(self, status: int, headers: Mapping[str, str], data: bytes) -> None:
        self.status = status
        self.headers = headers
        self.data = data


class _HttpxRequest(Request):
    """The token call uses the same HTTP client as the Gmail calls."""

    def __init__(self, http: httpx2.Client) -> None:
        self._http = http

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
        seconds = timeout if isinstance(timeout, int | float) else _TIMEOUT
        response = self._http.request(method, url, content=body, headers=headers, timeout=seconds)
        return _TokenResponse(response.status_code, response.headers, response.content)


class ServiceAccountAuthorizer:
    """A bearer token for the collector mailbox, with the readonly scope only."""

    def __init__(
        self,
        info: Mapping[str, object],
        subject: str,
        http: httpx2.Client,
        *,
        scope: str = GMAIL_READONLY_SCOPE,
    ) -> None:
        if scope not in _ALLOWED_SCOPES:
            raise ValueError("unsupported gmail scope")
        self.subject = subject
        self.scopes = (scope,)
        self._http = http
        self._credentials = service_account.Credentials.from_service_account_info(
            dict(info), scopes=list(self.scopes), subject=subject
        )

    def authorization(self) -> str:
        if not self._credentials.valid:
            try:
                self._credentials.refresh(_HttpxRequest(self._http))
            except Exception:
                raise GmailSyncError("unauthorized") from None
        token = self._credentials.token
        if not token:
            raise GmailSyncError("unauthorized")
        return f"Bearer {token}"


class HttpGmailClient:
    """Gmail REST via `httpx`. `format=raw` keeps the RFC 5322 bytes."""

    def __init__(self, http: httpx2.Client, authorizer: Authorizer) -> None:
        self._http = http
        self._authorizer = authorizer

    def get_profile(self) -> str:
        payload = self._json("GET", "/profile")
        return _required_str(payload, "historyId")

    def list_history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
        params: dict[str, str] = {
            "startHistoryId": start_history_id,
            "historyTypes": "messageAdded",
        }
        if page_token:
            params["pageToken"] = page_token
        response = self._send("GET", "/history", params)
        if response.status_code == 404:
            raise HistoryNotFound()
        payload = _payload(response)
        ids: list[str] = []
        for record in payload.get("history") or []:
            if not isinstance(record, dict):
                continue
            for added in record.get("messagesAdded") or []:
                if not isinstance(added, dict):
                    continue
                message = added.get("message")
                if isinstance(message, dict) and isinstance(message.get("id"), str):
                    ids.append(message["id"])
        return HistoryPage(
            history_id=_required_str(payload, "historyId"),
            message_ids=tuple(ids),
            next_page_token=_optional_str(payload, "nextPageToken"),
        )

    def list_messages(self, query: str, page_token: str | None) -> MessagePage:
        params = {"q": query, "maxResults": "100"}
        if page_token:
            params["pageToken"] = page_token
        payload = self._json("GET", "/messages", params)
        ids = [
            item["id"]
            for item in payload.get("messages") or []
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        return MessagePage(
            message_ids=tuple(ids), next_page_token=_optional_str(payload, "nextPageToken")
        )

    def get_message(self, message_id: str) -> GmailFetched | None:
        response = self._send("GET", f"/messages/{message_id}", {"format": "raw"})
        if response.status_code == 404:
            return None
        payload = _payload(response)
        raw = payload.get("raw")
        internal = payload.get("internalDate")
        thread_id = payload.get("threadId")
        if not isinstance(raw, str) or not isinstance(thread_id, str) or not thread_id:
            raise GmailSyncError("invalid_response")
        try:
            when = datetime.fromtimestamp(int(internal) / 1000, UTC)
            data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        except (TypeError, ValueError, OverflowError):
            raise GmailSyncError("invalid_response") from None
        labels = payload.get("labelIds") or []
        history = payload.get("historyId")
        return GmailFetched(
            message_id=_required_str(payload, "id"),
            thread_id=thread_id,
            history_id=str(history) if history is not None else None,
            label_ids=tuple(str(label) for label in labels) if isinstance(labels, list) else (),
            internal_date=when,
            raw=data,
        )

    def _json(
        self, method: str, path: str, params: dict[str, str] | None = None
    ) -> dict[str, object]:
        return _payload(self._send(method, path, params))

    def _send(
        self, method: str, path: str, params: dict[str, str] | None = None
    ) -> httpx2.Response:
        try:
            return self._http.request(
                method,
                _API + path,
                params=params,
                headers={"Authorization": self._authorizer.authorization()},
                timeout=_TIMEOUT,
            )
        except httpx2.HTTPError:
            raise GmailSyncError("unavailable") from None


def _payload(response: httpx2.Response) -> dict[str, object]:
    if response.status_code >= 400:
        raise GmailSyncError(_reason(response))
    try:
        payload = response.json()
    except json.JSONDecodeError:
        raise GmailSyncError("invalid_response") from None
    if not isinstance(payload, dict):
        raise GmailSyncError("invalid_response")
    return payload


def load_service_account(path: Path) -> dict[str, object]:
    """The key file contents, or ValueError with no key material in the message."""
    try:
        info = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_FILE cannot be read") from exc
    if not isinstance(info, dict) or info.get("type") != "service_account":
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_FILE is not a service account key")
    return info


def _reason(response: httpx2.Response) -> str:
    try:
        body = response.json()
    except json.JSONDecodeError:
        return "request_failed"
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return "request_failed"
    errors = error.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        reason = errors[0].get("reason")
        if isinstance(reason, str) and reason.isidentifier():
            return reason[:64]
    status = error.get("status")
    if isinstance(status, str) and status.replace("_", "").isalnum():
        return status[:64]
    return "request_failed"


def _required_str(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str) and value:
        return value
    if isinstance(value, int):
        return str(value)
    raise GmailSyncError("invalid_response")


def _optional_str(payload: Mapping[str, object], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and value else None
