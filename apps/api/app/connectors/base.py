"""The `MailSource` interface and the normalized message every source produces."""

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from enum import StrEnum
from typing import ClassVar, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import MessageSource

_MESSAGE_ID = re.compile(r"<([^<>\s]+)>")


def parse_message_ids(value: str | None) -> tuple[str, ...]:
    """Message-IDs in header order as `<id>`, without duplicates.

    Bare ids without angle brackets are accepted when the header has none at all.
    """
    if not value:
        return ()
    found = _MESSAGE_ID.findall(value) or value.split()
    ids: list[str] = []
    for raw in found:
        normalized = f"<{raw.strip('<>')}>"
        if raw.strip("<>") and normalized not in ids:
            ids.append(normalized)
    return tuple(ids)


def normalize_message_id(value: str | None) -> str | None:
    ids = parse_message_ids(value)
    return ids[0] if ids else None


def _normalize_addresses(values: Iterable[str]) -> tuple[str, ...]:
    addresses: list[str] = []
    for raw in values:
        address = raw.strip().lower()
        if address and address not in addresses:
            addresses.append(address)
    return tuple(addresses)


class MailAttachment(BaseModel):
    """One named part kept so a later forward can send the bytes, not only the name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    filename: str = Field(min_length=1)
    content_type: str | None = None
    # None when the part was named but its bytes could not be read.
    content: bytes | None = None


class GmailMetadata(BaseModel):
    """Gmail fields kept as explicit metadata, never inferred from the message."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    message_id: str = Field(min_length=1, max_length=64)
    thread_id: str = Field(min_length=1, max_length=64)
    history_id: str | None = Field(default=None, max_length=32)
    label_ids: tuple[str, ...] = ()


class NormalizedMessage(BaseModel):
    """One fetched email in the shape the pipeline consumes, whatever its source."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: MessageSource
    # File path (with `#index` inside an mbox) or Gmail message id.
    source_ref: str = Field(min_length=1)

    rfc_message_id: str | None = None
    in_reply_to: str | None = None
    # Oldest first, as in the `References` header.
    reference_ids: tuple[str, ...] = ()

    subject: str | None = None
    from_address: str | None = Field(default=None, max_length=320)
    from_name: str | None = None
    to_addresses: tuple[str, ...] = ()
    cc_addresses: tuple[str, ...] = ()
    # Lowercased header name -> values in order.
    headers: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    # `Date` header; absent or unparseable dates stay None.
    sent_at: AwareDatetime | None = None
    # Business time: Gmail internalDate, or the `Date` header for local imports.
    internal_date: AwareDatetime

    body_text: str | None = None
    body_html: str | None = None
    attachment_names: tuple[str, ...] = ()
    # The RFC 5322 bytes, when the source still has them. Absent for a Gmail id alone.
    raw_source: bytes | None = None
    # Named parts in display order. Classification keeps using `attachment_names` only.
    attachments: tuple[MailAttachment, ...] = ()

    gmail: GmailMetadata | None = None

    @field_validator("rfc_message_id", "in_reply_to", mode="before")
    @classmethod
    def _normalize_message_id(cls, value: object) -> object:
        return normalize_message_id(value) if isinstance(value, str) else value

    @field_validator("reference_ids", mode="before")
    @classmethod
    def _parse_references(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_message_ids(value)
        if isinstance(value, Iterable):
            return tuple(i for raw in value for i in parse_message_ids(str(raw)))
        return value

    @field_validator("from_address", mode="before")
    @classmethod
    def _lower_from_address(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @field_validator("to_addresses", "cc_addresses")
    @classmethod
    def _normalize_recipients(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _normalize_addresses(value)

    @field_validator("headers", mode="before")
    @classmethod
    def _lower_header_names(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        merged: dict[str, list[str]] = {}
        for name, values in value.items():
            items = [values] if isinstance(values, str) else list(values)
            merged.setdefault(str(name).strip().lower(), []).extend(items)
        return merged

    @field_validator("sent_at", "internal_date")
    @classmethod
    def _to_utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def _gmail_metadata_matches_source(self) -> Self:
        if self.source == MessageSource.GMAIL and self.gmail is None:
            raise ValueError("gmail messages need Gmail metadata")
        if self.source != MessageSource.GMAIL and self.gmail is not None:
            raise ValueError("only gmail messages carry Gmail metadata")
        return self


class FetchErrorCode(StrEnum):
    READ_FAILED = "read_failed"
    PARSE_FAILED = "parse_failed"
    UNSUPPORTED_FILE = "unsupported_file"


class FetchFailure(BaseModel):
    """An item the source could not turn into a message; the batch carries on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_ref: str = Field(min_length=1)
    code: FetchErrorCode
    detail: str = ""


class MailSource(ABC):
    """Where mail comes from. Every implementation yields the same normalized objects."""

    kind: ClassVar[MessageSource]

    @abstractmethod
    def fetch(self) -> Iterator[NormalizedMessage | FetchFailure]:
        """Yield messages in source order. A broken item yields a failure instead of raising."""

    def close(self) -> None:
        """Release connections held by the source. File import holds none."""
        return None

    def finish_sync(self) -> dict[str, object] | None:
        """Persist this source's cursor after the caller has stored every yielded message.

        Sources without a cursor return None. Called only when `fetch` finished
        without raising, so a failed run does not advance the cursor.
        """
        return None
