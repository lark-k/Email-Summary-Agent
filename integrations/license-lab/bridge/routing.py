"""Map a classified customer request to the pinned Agent's read tools and stagers."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from license_agent.config import Settings
from license_agent.llm.prompts import IdentifierHints
from license_agent.message import ParsedMessage
from license_agent.proposals import ProposalStore
from license_agent.reset_pipeline import (
    ResetExtraction,
    extract_reset_hints,
    stage_reset_from_extraction,
)
from license_agent.tools import find
from license_agent.tools.extract import TrialExtraction
from license_agent.trial_pipeline import stage_trial_from_extraction
from license_agent.v1_client import V1Client
from pydantic import BaseModel, ConfigDict, Field


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    conversation: int = Field(gt=0)
    thread_id: str = Field(min_length=1, max_length=160)
    message_id: str = Field(min_length=1, max_length=256)
    rfc_id: str = Field(max_length=512)
    intent: Literal["activation", "reset", "renew", "trial"]
    sender: str = Field(max_length=320)
    subject: str = Field(max_length=512)
    posts: list[str] = Field(min_length=1, max_length=12)
    source: Literal["archive", "fixture"]

    @property
    def testable(self) -> bool:
        return (
            self.source == "fixture"
            and self.sender == "ada@northwind.test"
            and self.rfc_id.strip("<>").endswith("@fixture.test")
        )

    def parsed(self):
        return ParsedMessage(
            message_id=self.message_id,
            thread_id=self.thread_id,
            rfc822_message_id=self.rfc_id,
            references=None,
            from_address=self.sender,
            subject=self.subject,
            body_text="\n".join(self.posts),
        )


class Review(Exception):
    """Only controlled reason codes are exposed to either console."""


def rows(envelope: dict) -> list[dict]:
    if error := envelope.get("error"):
        code = error.get("code")
        if code in {"invalid_email_domain", "freemail_domain"}:
            raise Review("customer_unclear")
        if code in {"not_found", "license_not_found", "customer_not_found"}:
            return []
        raise RuntimeError("license_lookup_failed")
    result = envelope.get("data")
    if not isinstance(result, list) or not all(isinstance(x, dict) for x in result):
        raise RuntimeError("invalid_license_response")
    if envelope.get("meta", {}).get("page", {}).get("total", len(result)) > len(result):
        raise Review("ambiguous_match")
    return result


def one(matches, reason):
    if len(matches) != 1:
        raise Review("ambiguous_match" if matches else reason)
    return matches[0]


def field(text: str, labels: str) -> str:
    values = {
        s.strip()
        for s in re.findall(rf"(?im)^[ \t]*(?:{labels})[ \t]*[:：][ \t]*([^\n\r]+)", text)
        if s.strip()
    }
    if len(values) > 1:
        raise Review("conflicting_fields")
    return next(iter(values), "")


def resolve(client, request, customer_id):
    msg = request.parsed()
    hints = extract_reset_hints(
        triggering_message=msg, thread_messages=None, hints=IdentifierHints()
    )
    key = field(msg.body_text, "license key|licence key|授权码|许可密钥")
    serial = field(msg.body_text, "serial(?: number)?|序列号")
    keys = {s.casefold(): s for s in (*hints.license_keys, key) if s}
    serials = {s.casefold(): s for s in (*hints.serial_numbers, serial) if s}
    if len(keys) > 1 or len(serials) > 1:
        raise Review("conflicting_fields")
    if not (keys or serials):
        raise Review("target_missing")
    licenses = rows(find.find_licenses_by_customer(client, customer_id))
    if keys:
        key_match = one(
            rows(find.find_license_by_key(client, next(iter(keys.values())))), "target_missing"
        )
        licenses = [item for item in licenses if item["id"] == key_match["id"]]
    if serials:
        result = rows(find.find_serial_by_customer_number(client, next(iter(serials.values()))))
        serial_match = one(result, "target_missing")
        licenses = [item for item in licenses if item["id"] == serial_match["licenseId"]]
    record = one(licenses, "target_mismatch")
    if record["customerId"] != customer_id or record.get("superseded"):
        raise Review("target_mismatch")
    return record


def stage_trial(settings, client, store, request, customer):
    msg = request.parsed()
    text = msg.body_text
    product = field(text, "product(?: name)?|产品(?:名称)?")
    if not product or product not in settings.product_map:
        raise Review("product_missing")
    seats = field(text, "seats|users|授权数量|席位")
    if not re.fullmatch(r"[0-9]{1,4}", seats) or not 1 <= int(seats) <= 1000:
        raise Review("seats_missing")
    contact = customer.get("matchedContact") or {}
    extraction = TrialExtraction(
        is_trial_request=True,
        company_name=customer.get("companyName") or "",
        company_address="",
        company_phone="",
        country="",
        contact_first_name=contact.get("firstName") or "",
        contact_last_name=contact.get("lastName") or "",
        contact_email=request.sender,
        product_name_hint=product,
        requested_seats=int(seats),
        rationale="Customer and product matched using the structured trial request.",
    )
    outcome = stage_trial_from_extraction(
        settings=settings,
        v1_client=client,
        proposal_store=store,
        extraction=extraction,
        triggering_message=msg,
        thread_messages=None,
        hints=IdentifierHints(emails=(request.sender,)),
        requested_by=request.sender,
    )
    if not outcome.proposal:
        raise Review("fields_unclear")
    return outcome.proposal


def stage(request: Request, settings: Settings, client: V1Client, store: ProposalStore):
    """Return only status metadata. Registration, confirmation and execution are separate."""
    result = {"state": "review", "matched": "none"}
    try:
        if not request.sender or not any(request.posts):
            raise Review("incomplete_mail")
        customer = one(
            rows(find.find_customer_by_email_domain(client, request.sender)), "customer_missing"
        )
        if (
            (customer.get("matchedContact") or {}).get("email") or ""
        ).lower() != request.sender.lower():
            raise Review("customer_unclear")
        if request.testable and customer["customerId"] != "lab-customer":
            raise Review("customer_unclear")
        result["matched"] = "customer"
        if request.intent == "trial":
            if not request.testable:
                raise Review("archive_read_only")
            proposal = stage_trial(settings, client, store, request, customer)
        else:
            license_row = resolve(client, request, customer["customerId"])
            result["matched"] = "license"
            license_id = license_row["id"]
            if request.intent == "activation":
                serials = rows(find.list_serials_for_license(client, license_id))
                try:
                    expired = (
                        date.fromisoformat(license_row.get("expirationDate") or "") < date.today()
                    )
                except ValueError:
                    raise Review("expiry_missing") from None
                reason = (
                    "expired_license" if expired else "check_activation" if serials else "no_serial"
                )
                return {**result, "state": "diagnosed", "reason": reason}
            if not request.testable:
                raise Review("archive_read_only")
            if license_id != "lab-license":
                raise Review("target_mismatch")
            if request.intent == "reset":
                if re.search(r"(?i)password|密码", request.parsed().body_text):
                    raise Review("target_mismatch")
                # Upstream reset_all_serials always affects the entire license.
                serial = one(rows(find.list_serials_for_license(client, license_id)), "no_serial")
                if (
                    not serial.get("serialNumber")
                    or serial.get("superseded")
                    or serial.get("status") != 1
                ):
                    raise Review("target_mismatch")
                outcome = stage_reset_from_extraction(
                    extraction=ResetExtraction(
                        license_keys=(license_row["licenseKey"],),
                        serial_numbers=(serial["serialNumber"],),
                        customer_emails=(request.sender,),
                    ),
                    settings=settings,
                    v1_client=client,
                    proposal_store=store,
                    triggering_message=request.parsed(),
                    requested_by=request.sender,
                )
                if not outcome.proposal:
                    raise Review("target_mismatch")
                proposal = outcome.proposal
            else:
                expires = field(
                    request.parsed().body_text, "renew until|new expiration date|续期至"
                )
                try:
                    target = date.fromisoformat(expires)
                    current = date.fromisoformat(license_row.get("expirationDate") or "")
                except ValueError:
                    raise Review("expiry_missing") from None
                if target <= max(date.today(), current):
                    raise Review("expiry_invalid")
                proposal = store.create(
                    action="renew",
                    payload={
                        "licenseId": license_id,
                        "expires": target.isoformat(),
                        "justification": "Customer requested an explicit later expiry date.",
                    },
                    thread_id=request.thread_id,
                    triggering_message_id=request.rfc_id or request.message_id,
                    requested_by=request.sender,
                )
        return {**result, "state": "staged", "proposal_id": proposal.id}
    except Review as exc:
        return {**result, "reason": str(exc)}
