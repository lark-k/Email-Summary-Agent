"""Weekly operating measures, and annotation exports."""

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.learning.operations import export_parsing_case
from app.models import Annotation, Category, Classification, MailGroup, Message
from app.models.enums import UserRole
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm
from tests.test_classify import classification, prepare
from tests.test_threads import at, msg

SHANGHAI = ZoneInfo("Asia/Shanghai")
WEEK = date(2026, 11, 9)
IN_WEEK = datetime(2026, 11, 10, 9, tzinfo=SHANGHAI)


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def category_id(session: Session, code: str) -> int:
    return session.scalars(select(Category.id).where(Category.code == code)).one()


def test_retired_reason_is_not_counted_or_accepted(admin: TestClient) -> None:
    assert "example_disagreement" not in admin.get("/api/review").json()["counts"]
    assert admin.get("/api/review?reason=example_disagreement").status_code == 422


def _classified(session: Session, rfc_id: str, **values: object) -> int:
    if session.scalar(select(MailGroup.id).where(MailGroup.address == "sales@example.com")) is None:
        session.add(MailGroup(address="sales@example.com", name="Sales"))
        session.flush()
    (thread_id,) = prepare(
        session,
        msg(
            rfc_id,
            at(4, 12),
            subject=rfc_id,
            body_text="Hello there",
            to_addresses=["sales@example.com"],
        ),
    )
    fields: dict[str, object] = {
        "confidence": 0.95,
        "review_reasons": [],
        "needs_review": False,
    }
    fields.update(values)
    session.add(
        Classification(
            thread_id=thread_id,
            category_id=category_id(session, "inquiry"),
            created_at=IN_WEEK,
            confidence=fields["confidence"],  # type: ignore[arg-type]
            review_reasons=fields["review_reasons"],  # type: ignore[arg-type]
            needs_review=fields["needs_review"],  # type: ignore[arg-type]
        )
    )
    session.flush()
    return thread_id


def test_weekly_rates_use_threads_that_became_visible(
    admin: TestClient, db_session: Session
) -> None:
    low = _classified(
        db_session,
        "<low@x>",
        confidence=0.2,
        review_reasons=["low_confidence"],
        needs_review=True,
    )
    kept = _classified(db_session, "<kept@x>")
    created = admin.post(
        f"/api/threads/{kept}/annotations",
        json={"stage": "classification", "field": "category", "value": "demo", "reason": "demo"},
    )
    assert created.status_code == 201, created.text
    annotation = db_session.get_one(Annotation, created.json()["id"])
    annotation.created_at = IN_WEEK
    db_session.flush()

    response = admin.get("/api/metrics/operations", params={"week": WEEK.isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["week_start"] == "2026-11-09"
    assert body["week_end"] == "2026-11-16"
    assert (body["visible"], body["corrected"], body["in_review"], body["low_confidence"]) == (
        2,
        1,
        1,
        1,
    )
    assert (body["correction_rate"], body["review_rate"], body["low_confidence_share"]) == (
        0.5,
        0.5,
        0.5,
    )
    assert low > 0
    refused = admin.get("/api/metrics/operations", params={"week": "2026-11-10"})
    assert refused.status_code == 409
    assert refused.json()["error"]["details"][0]["code"] == "week_not_monday"


def test_samples_do_not_inflate_review_or_low_confidence_rates(
    admin: TestClient, db_session: Session
) -> None:
    for name in ("sample", "mixed", "regular"):
        tid = _classified(
            db_session, f"<{name}@x>", needs_review=True, review_reasons=["low_confidence"]
        )
        row = classification(db_session, tid)
        if name != "regular":
            row.platform_result = {"reasons": ["low_match_sample"]}
        if name == "mixed":
            row.review_reasons = ["low_confidence", "possible_marketing"]
    db_session.flush()
    body = admin.get("/api/metrics/operations", params={"week": WEEK.isoformat()}).json()
    assert (body["visible"], body["in_review"], body["low_confidence"]) == (3, 2, 1)
    assert (body["review_rate"], body["low_confidence_share"]) == (0.6667, 0.3333)


def test_category_acceptance_is_exported_but_not_counted_as_a_correction(
    admin: TestClient, db_session: Session
) -> None:
    tid = _classified(
        db_session,
        "<accepted@x>",
        confidence=0.3,
        review_reasons=["low_confidence"],
        needs_review=True,
    )
    created = admin.post(
        f"/api/threads/{tid}/annotations",
        json={
            "stage": "classification",
            "field": "category",
            "value": "inquiry",
            "action": "accept",
        },
    )
    assert created.status_code == 201, created.text
    db_session.get_one(Annotation, created.json()["id"]).created_at = IN_WEEK
    db_session.flush()
    metrics = admin.get("/api/metrics/operations", params={"week": WEEK.isoformat()}).json()
    assert metrics["visible"] == 1
    assert metrics["corrected"] == metrics["in_review"] == metrics["correction_rate"] == 0
    confirm(admin, created.json(), "train")
    assert json.loads(admin.get("/api/annotations/export").text)["action"] == "accept"


def test_annotations_export_as_jsonl_for_an_admin(admin: TestClient, db_session: Session) -> None:
    thread_id = _classified(db_session, "<export@x>")
    created = admin.post(
        f"/api/threads/{thread_id}/annotations",
        json={
            "stage": "summary",
            "field": "summary_en",
            "value": "A short summary.",
            "reason": "clearer",
        },
    )
    assert created.status_code == 201, created.text

    confirm(admin, created.json(), "train")
    exported = admin.get("/api/annotations/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/jsonl")
    (line,) = exported.text.splitlines()
    record = json.loads(line)
    assert record["field"] == "summary_en"
    assert record["new_value"] == "A short summary."
    assert record["thread_id"] == thread_id
    assert "reason" in record


def test_parsing_annotation_becomes_a_regression_case(
    admin: TestClient, db_session: Session, tmp_path: Path
) -> None:
    (thread_id,) = prepare(
        db_session,
        msg(
            "<parse@x>",
            at(4, 8),
            subject="Please keep this",
            body_text="Please keep this sentence.\n\nThanks,\nAnn",
            attachment_names=("order.pdf",),
        ),
    )
    message_id = db_session.scalar(select(Message.id).where(Message.rfc_message_id == "<parse@x>"))
    assert message_id is not None
    created = admin.post(
        f"/api/threads/{thread_id}/annotations",
        json={
            "stage": "parsing",
            "field": "cleaned_body",
            "message_id": message_id,
            "value": "Please keep this sentence.",
            "reason": "The sign-off should go.",
        },
    )
    assert created.status_code == 201, created.text
    refused = admin.post(f"/api/annotations/{created.json()['id']}/parsing-case")
    assert refused.status_code == 409
    assert refused.json()["error"]["details"][0]["code"] == "parsing_cases_dir_unset"

    name = export_parsing_case(db_session, created.json()["id"], tmp_path)
    expected = json.loads((tmp_path / f"{name}.expected.json").read_text(encoding="utf-8"))
    assert expected["text"] == "Please keep this sentence."
    assert expected["note"] == "The sign-off should go."
    assert expected["attachments"] == ["order.pdf"]
    assert b"Please keep this sentence." in (tmp_path / f"{name}.eml").read_bytes()

    other = _classified(db_session, "<not-parsing@x>")
    category = admin.post(
        f"/api/threads/{other}/annotations",
        json={"stage": "classification", "field": "category", "value": "demo"},
    )
    assert category.status_code == 201, category.text
    with pytest.raises(AppError) as caught:
        export_parsing_case(db_session, category.json()["id"], tmp_path)
    assert caught.value.details is not None
    assert caught.value.details[0]["code"] == "parsing_annotation_required"
