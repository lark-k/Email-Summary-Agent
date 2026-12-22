from math import ceil
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.access import Access, ScopeGrant
from app.admin.common import Paging
from app.admin.review import review_queue
from app.admin.review_rules import QueueView
from app.core.errors import AppError
from app.models import Category, Classification, MailGroup, Message
from app.models.enums import UserRole
from tests.api_utils import SALES, SUPPORT, seed_threads, sign_in, thread_of
from tests.test_classify import prepare
from tests.test_threads import at, msg

NONE = {
    "invalid_output": 0,
    "low_confidence": 0,
    "unclassified": 0,
    "possible_marketing": 0,
    "unknown_group": 0,
    "example_disagreement": 0,
    "restricted": 0,
    "license_review": 0,
    "low_match_sample": 0,
}


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    return seed_threads(db_session)


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def queue(api: TestClient, **params: Any) -> dict[str, Any]:
    response = api.get("/api/review", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def subjects(api: TestClient, **params: Any) -> list[str]:
    return [t["subject"] for t in queue(api, **params)["items"]]


def classify_as(session: Session, rfc_id: str, **values: Any) -> None:
    session.execute(
        update(Classification)
        .where(Classification.thread_id == thread_of(session, rfc_id))
        .values(**values)
    )


def unclassified_id(session: Session) -> int:
    return session.scalars(select(Category.id).where(Category.code == "unclassified")).one()


@pytest.fixture
def flagged(groups: dict[str, MailGroup], db_session: Session) -> None:
    """One thread per reason; "Demo elsewhere" already reached no known group."""
    unclassified = unclassified_id(db_session)
    classify_as(
        db_session,
        "<o@x>",
        category_id=unclassified,
        confidence=None,
        review_reasons=["invalid_output"],
        needs_review=True,
    )
    classify_as(db_session, "<q@x>", category_id=unclassified, confidence=0.95)
    classify_as(
        db_session,
        "<d@x>",
        confidence=0.3,
        review_reasons=["low_confidence"],
        needs_review=True,
    )
    classify_as(
        db_session,
        "<i@x>",
        is_marketing=True,
        review_reasons=["possible_marketing"],
        needs_review=True,
    )


def test_unknown_group_only_by_default(admin: TestClient, groups: dict[str, MailGroup]) -> None:
    body = queue(admin)

    (item,) = body["items"]
    assert item["subject"] == "Demo elsewhere"
    assert item["category_scores"] == []
    assert (item["reasons"], item["risk"], item["groups"]) == (["unknown_group"], 0.4, [])
    assert body["counts"] == NONE | {"unknown_group": 1}
    assert (body["total"], body["page"], body["page_size"]) == (1, 1, 20)


@pytest.mark.usefixtures("groups")
class TestReviewRisk:
    @pytest.mark.parametrize(
        ("confidence", "risk"), [(None, None), (0.0, 1.0), (0.72, 0.28), (1.0, 0.0)]
    )
    def test_low_confidence_uses_only_the_current_score(
        self, admin: TestClient, db_session: Session, confidence: float | None, risk: float | None
    ) -> None:
        scores = [{"code": "demo", "probability": 0.98}]
        classify_as(
            db_session,
            "<q@x>",
            confidence=confidence,
            category_scores=scores,
            review_reasons=["low_confidence"],
            needs_review=True,
        )
        body = queue(admin, reason="low_confidence")
        (item,) = body["items"]
        assert item["risk"] == risk and item["reasons"] == ["low_confidence"]
        assert item["confidence"] == confidence and item["category_scores"] == scores
        assert body["view_counts"] == {"pending": 2, "license": 0, "quality": 0}
        assert body["counts"] == NONE | {"low_confidence": 1, "unknown_group": 1}

    def test_independent_reasons_with_and_without_confidence(
        self, admin: TestClient, db_session: Session
    ) -> None:
        classify_as(db_session, "<u@x>", confidence=None, review_reasons=["low_confidence"])
        classify_as(db_session, "<d@x>", confidence=None, review_reasons=["invalid_output"])
        classify_as(db_session, "<i@x>", confidence=None, review_reasons=["possible_marketing"])
        classify_as(
            db_session,
            "<q@x>",
            category_id=unclassified_id(db_session),
            confidence=0.72,
            review_reasons=["low_confidence"],
        )
        assert [(item["risk"], item["reasons"]) for item in queue(admin)["items"]] == [
            (1.0, ["invalid_output"]),
            (0.9, ["unclassified", "low_confidence"]),
            (0.5, ["possible_marketing"]),
            (0.4, ["unknown_group", "low_confidence"]),
        ]

    def test_nulls_follow_real_zero_and_ties_stay_stable_across_pages(
        self, admin: TestClient, db_session: Session
    ) -> None:
        for rfc_id, score in [("<q@x>", None), ("<d@x>", 1.0), ("<i@x>", None), ("<o@x>", 1.0)]:
            classify_as(db_session, rfc_id, confidence=score, review_reasons=["low_confidence"])
        expected = [
            ("Demo elsewhere", 0.4),
            ("Demo", 0.0),
            ("Old quote", 0.0),
            ("Inquiry", None),
            ("Quote", None),
        ]
        for size in (1, 2, 5):
            page_count = ceil(len(expected) / size)
            pages = [queue(admin, page=p, page_size=size) for p in range(1, page_count + 1)]
            assert all(page["total"] == len(expected) for page in pages)
            assert [(i["subject"], i["risk"]) for page in pages for i in page["items"]] == expected


@pytest.mark.usefixtures("flagged")
class TestQueue:
    def test_unclassified_keeps_its_business_category_scores(
        self, admin: TestClient, db_session: Session
    ) -> None:
        scores = [
            {"code": "quote_new", "probability": 0.46},
            {"code": "quote_extend", "probability": 0.41},
            {"code": "demo", "probability": 0.13},
        ]
        classify_as(db_session, "<q@x>", category_scores=scores, confidence=0.46)

        items = queue(admin, reason="unclassified")["items"]
        item = next(item for item in items if item["subject"] == "Quote")
        assert item["category"] == "unclassified"
        assert item["category_scores"] == scores
        assert item["confidence"] == 0.46

    def test_most_likely_wrong_first(self, admin: TestClient) -> None:
        items = queue(admin)["items"]

        assert [(t["subject"], t["reasons"], t["risk"]) for t in items] == [
            ("Old quote", ["invalid_output", "unclassified"], 1.0),
            ("Quote", ["unclassified"], 0.9),
            ("Demo", ["low_confidence"], 0.7),
            ("Inquiry", ["possible_marketing"], 0.5),
            ("Demo elsewhere", ["unknown_group"], 0.4),
        ]
        assert items[1]["category"] == "unclassified"

    def test_lowest_confidence_beats_unclassified(
        self, admin: TestClient, db_session: Session
    ) -> None:
        classify_as(db_session, "<d@x>", confidence=0.05)

        assert subjects(admin)[:3] == ["Old quote", "Demo", "Quote"]

    def test_counts(self, admin: TestClient) -> None:
        assert queue(admin)["counts"] == {
            "invalid_output": 1,
            "low_confidence": 1,
            "unclassified": 2,
            "possible_marketing": 1,
            "unknown_group": 1,
            "example_disagreement": 0,
            "restricted": 0,
            "license_review": 0,
            "low_match_sample": 0,
        }

    def test_reason_filter_keeps_the_counts(self, admin: TestClient) -> None:
        body = queue(admin, reason="low_confidence")

        assert [t["subject"] for t in body["items"]] == ["Demo"]
        assert body["total"] == 1
        assert body["counts"]["unclassified"] == 2
        assert subjects(admin, reason=["possible_marketing", "unknown_group"]) == [
            "Inquiry",
            "Demo elsewhere",
        ]

    def test_group(self, admin: TestClient, groups: dict[str, MailGroup]) -> None:
        body = queue(admin, group_id=groups[SALES].id)

        assert [t["subject"] for t in body["items"]] == ["Old quote", "Quote", "Inquiry"]
        assert body["counts"] == NONE | {
            "invalid_output": 1,
            "unclassified": 2,
            "possible_marketing": 1,
        }

    def test_unknown_group_id(self, admin: TestClient) -> None:
        assert admin.get("/api/review", params={"group_id": 999}).status_code == 404

    def test_pages(self, admin: TestClient) -> None:
        second = queue(admin, page=2, page_size=2)

        assert [t["subject"] for t in second["items"]] == ["Demo", "Inquiry"]
        assert (second["total"], second["page"], second["page_size"]) == (5, 2, 2)

    @pytest.mark.parametrize(
        ("rfc_id", "category", "subject"),
        [("<d@x>", "demo", "Demo"), ("<o@x>", "unclassified", "Old quote")],
    )
    def test_accept_and_revoke_category(
        self, admin: TestClient, db_session: Session, rfc_id: str, category: str, subject: str
    ) -> None:
        thread_id = thread_of(db_session, rfc_id)
        before = queue(admin)
        response = admin.post(
            f"/api/threads/{thread_id}/annotations",
            json={
                "stage": "classification",
                "field": "category",
                "value": category,
                "action": "accept",
            },
        )
        assert response.status_code == 201, response.text
        assert subject not in subjects(admin)
        assert queue(admin)["total"] == before["total"] - 1
        assert admin.post(f"/api/annotations/{response.json()['id']}/revoke").status_code == 200
        assert queue(admin)["counts"] == before["counts"]
        assert subject in subjects(admin)

    def test_annotations_settle_threads(
        self, admin: TestClient, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        def annotate(rfc_id: str, field: str, stage: str, value: Any, **extra: Any) -> None:
            response = admin.post(
                f"/api/threads/{thread_of(db_session, rfc_id)}/annotations",
                json={"stage": stage, "field": field, "value": value, **extra},
            )
            assert response.status_code == 201, response.text

        annotate("<d@x>", "category", "classification", "demo")
        annotate("<q@x>", "category", "classification", "quote_new")
        # Confirming the model's call settles it too.
        annotate("<i@x>", "is_marketing", "filtering", True)
        elsewhere = db_session.scalars(select(Message.id).where(Message.rfc_message_id == "<u@x>"))
        annotate("<u@x>", "group_ids", "parsing", [groups[SALES].id], message_id=elsewhere.one())

        assert subjects(admin) == ["Old quote"]


@pytest.fixture
def sampled(groups: dict[str, MailGroup], db_session: Session) -> None:
    # Two pure samples in different groups, one with independent mandatory work,
    # one unsampled low match, and a normal legacy unclassified result.
    for rfc_id in ("<q@x>", "<d@x>", "<u@x>", "<i@x>"):
        sample = rfc_id != "<i@x>"
        classify_as(
            db_session,
            rfc_id,
            category_id=unclassified_id(db_session),
            platform_result={
                "provider": "f94",
                "model": "test",
                "fit": 0.001,
                "automatic": False,
                "reasons": ["low_match_sample"] if sample else [],
            },
            review_reasons=["low_confidence"] if sample else [],
            needs_review=sample,
        )
    classify_as(db_session, "<o@x>", category_id=unclassified_id(db_session))


@pytest.mark.usefixtures("sampled")
class TestReviewViews:
    def test_counts_before_reason_and_paging(self, admin: TestClient) -> None:
        views = {"pending": 2, "license": 0, "quality": 2}
        pending = queue(admin, reason="unknown_group")
        assert pending["view_counts"] == views
        assert pending["counts"] == NONE | {
            "unknown_group": 1,
            "unclassified": 1,
            "low_match_sample": 1,
        }
        assert pending["total"] == 1
        (item,) = pending["items"]
        assert item["reasons"] == ["unknown_group", "low_match_sample"]
        assert item["risk"] == 0.4 and item["needs_review"]
        assert subjects(admin, reason="unclassified") == ["Old quote"]
        assert not subjects(admin, reason="low_confidence")
        assert not subjects(admin, view="license")
        assert admin.get("/api/review?view=wrong").status_code == 422

        pages = [queue(admin, view="quality", page=p, page_size=1) for p in (1, 2)]
        assert {p["items"][0]["subject"] for p in pages} == {"Quote", "Demo"}
        for page in pages:
            assert page["view_counts"] == views
            assert page["counts"] == NONE | {"low_match_sample": 2}
            assert page["total"] == 2
            (item,) = page["items"]
            assert item["reasons"] == ["low_match_sample"] and not item["needs_review"]
        assert admin.get("/api/threads?needs_review=true").json()["total"] == 2

    def test_group_and_scope(
        self, admin: TestClient, groups: dict[str, MailGroup], db_session: Session
    ) -> None:
        sales = groups[SALES].id
        body = queue(admin, view="quality", group_id=sales)
        assert body["view_counts"] == {"pending": 1, "license": 0, "quality": 1}
        assert body["counts"] == NONE | {"low_match_sample": 1}
        assert [t["subject"] for t in body["items"]] == ["Quote"]

        support = frozenset({groups[SUPPORT].id})
        access = Access(
            False,
            (ScopeGrant(support, None, None),),
            support,
            None,
            None,
            unclassified_id(db_session),
        )
        page = review_queue(db_session, paging=Paging(), access=access, view=QueueView.QUALITY)
        assert page.view_counts == {"pending": 0, "license": 0, "quality": 1}
        assert page.counts == NONE | {"low_match_sample": 1}
        assert [t.subject for t in page.items] == ["Demo"]
        with pytest.raises(AppError):
            review_queue(db_session, paging=Paging(), access=access, group_id=sales)

    def test_superseded_locked_and_independent_reasons(
        self, admin: TestClient, db_session: Session
    ) -> None:
        classify_as(db_session, "<d@x>", locked_fields=["category"])
        assert subjects(admin, view="quality") == ["Quote"]
        row = db_session.scalar(
            select(Classification).where(Classification.thread_id == thread_of(db_session, "<q@x>"))
        )
        assert row and row.platform_result
        row.platform_result = {
            **row.platform_result,
            "reasons": ["incomplete_history", "low_match_sample"],
        }
        db_session.flush()
        assert not subjects(admin, view="quality")
        (item,) = queue(admin, reason="low_confidence")["items"]
        assert set(item["reasons"]) == {"low_confidence", "unclassified", "low_match_sample"}
        row.platform_result = {**row.platform_result, "reasons": ["insufficient_evidence"]}
        db_session.flush()
        (item,) = queue(admin, reason="low_confidence")["items"]
        assert set(item["reasons"]) == {"low_confidence", "unclassified"}
        assert queue(admin)["view_counts"] == {"pending": 3, "license": 0, "quality": 0}

    def test_audit_acceptance_and_revocation(self, admin: TestClient, db_session: Session) -> None:
        tid = thread_of(db_session, "<q@x>")
        url = f"/api/threads/{tid}"
        assert admin.get(url).json()["quality_sample"]
        response = admin.post(
            f"{url}/annotations",
            json={
                "stage": "classification",
                "field": "category",
                "value": "unclassified",
                "action": "accept",
            },
        )
        assert response.status_code == 201, response.text
        assert subjects(admin, view="quality") == ["Demo"]
        detail = admin.get(url).json()
        assert detail["platform"]["reasons"] == ["low_match_sample"]
        assert not detail["quality_sample"]
        assert not detail["needs_review"] and detail["classification"]["locked_fields"] == [
            "category"
        ]
        assert admin.post(f"/api/annotations/{response.json()['id']}/revoke").status_code == 200
        assert set(subjects(admin, view="quality")) == {"Quote", "Demo"}
        assert admin.get(url).json()["quality_sample"]


def test_pending_threads_wait_for_classification(
    admin: TestClient, groups: dict[str, MailGroup], db_session: Session
) -> None:
    prepare(db_session, msg("<p@x>", at(2, 17), subject="Pending", to_addresses=[SALES]))
    prepare(
        db_session,
        msg("<p2@x>", at(2, 18), subject="Pending elsewhere", to_addresses=["a@partner.example"]),
    )

    assert subjects(admin) == ["Pending elsewhere", "Demo elsewhere"]


def test_viewers_cannot_open_the_queue(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session, UserRole.VIEWER)

    response = api.get("/api/review")

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "forbidden"}}


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/review").status_code == 401
