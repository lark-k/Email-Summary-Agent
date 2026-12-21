from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import Classification, MailGroup, Message
from app.models.enums import UserRole
from tests.api_utils import SALES, SUPPORT, seed_threads, sign_in, thread_of
from tests.test_classify import prepare
from tests.test_threads import at, msg

# Latest customer mail first.
ALL = ["Demo elsewhere", "Inquiry", "Demo", "Quote", "Old quote"]


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    return seed_threads(db_session)


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def page(api: TestClient, **params: Any) -> dict[str, Any]:
    response = api.get("/api/threads", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def subjects(api: TestClient, **params: Any) -> list[str]:
    return [t["subject"] for t in page(api, **params)["items"]]


@pytest.mark.usefixtures("groups")
class TestList:
    def test_threads_with_customer_mail_latest_first(self, viewer: TestClient) -> None:
        body = page(viewer)

        assert [t["subject"] for t in body["items"]] == ALL
        assert (body["total"], body["page"], body["page_size"]) == (5, 1, 20)

    def test_item(self, viewer: TestClient, db_session: Session) -> None:
        (inquiry,) = [t for t in page(viewer)["items"] if t["subject"] == "Inquiry"]

        assert inquiry == {
            "id": thread_of(db_session, "<i@x>"),
            "subject": "Inquiry",
            "customer": "Contoso",
            "assignment": {
                "customer": None,
                "source": None,
                "conflict": False,
                "candidates": [],
            },
            "suggestion": "Contoso",
            "groups": [
                {"id": inquiry["groups"][0]["id"], "address": SALES, "name": "Sales"},
                {"id": inquiry["groups"][1]["id"], "address": SUPPORT, "name": "Support"},
            ],
            "category": "inquiry",
            "category_name": "Inquiry",
            "priority": "medium",
            "status": "new",
            "pending": False,
            "needs_review": False,
            "confidence": 0.9,
            "category_scores": [],
            "platform": None,
            "license": None,
            "summary_en": "Wants a quote.",
            "summary_zh": "询价。",
            "last_customer_message_at": "2026-11-02T04:00:00Z",
            "last_message_at": "2026-11-02T04:00:00Z",
            "message_count": 2,
        }

    def test_unknown_group_thread_has_no_groups(self, viewer: TestClient) -> None:
        (elsewhere,) = [t for t in page(viewer)["items"] if t["subject"] == "Demo elsewhere"]

        assert elsewhere["groups"] == []

    def test_group(self, viewer: TestClient, groups: dict[str, MailGroup]) -> None:
        assert subjects(viewer, group_id=groups[SALES].id) == ["Inquiry", "Quote", "Old quote"]
        assert subjects(viewer, group_id=groups[SUPPORT].id) == ["Inquiry", "Demo"]

    def test_category(self, viewer: TestClient) -> None:
        assert subjects(viewer, category="demo") == ["Demo elsewhere", "Demo"]
        assert subjects(viewer, category=["demo", "quote_new"]) == [
            "Demo elsewhere",
            "Demo",
            "Quote",
        ]
        assert subjects(viewer, category="free_trial_new") == []

    def test_priority(self, viewer: TestClient) -> None:
        assert subjects(viewer, priority="high") == ["Quote"]
        assert subjects(viewer, priority=["low", "high"]) == ["Demo elsewhere", "Demo", "Quote"]

    def test_status(self, viewer: TestClient) -> None:
        assert subjects(viewer, status="replied") == ["Quote"]
        assert subjects(viewer, status=["new", "in_progress"]) == [s for s in ALL if s != "Quote"]

    def test_needs_review(self, viewer: TestClient, db_session: Session) -> None:
        db_session.execute(
            update(Classification)
            .where(Classification.thread_id == thread_of(db_session, "<d@x>"))
            .values(needs_review=True, review_reasons=["low_confidence"])
        )

        # The unknown group is also mandatory work, even without a classification flag.
        assert subjects(viewer, needs_review="true") == ["Demo elsewhere", "Demo"]
        assert subjects(viewer, needs_review="false") == ["Inquiry", "Quote", "Old quote"]

    def test_filters_combine(self, viewer: TestClient, groups: dict[str, MailGroup]) -> None:
        assert subjects(viewer, group_id=groups[SUPPORT].id, priority="low") == ["Demo"]
        assert subjects(viewer, group_id=groups[SALES].id, category="demo") == []

    @pytest.mark.parametrize(
        ("params", "expected"),
        [
            ({"date_from": "2026-11-01", "date_to": "2026-11-01"}, ["Old quote"]),
            ({"date_from": "2026-11-02", "date_to": "2026-11-02"}, ALL),
            ({"date_to": "2026-11-01"}, ["Old quote"]),
            ({"date_from": "2026-11-02"}, ALL),
            ({"date_from": "2026-11-03"}, []),
        ],
    )
    def test_dates(self, viewer: TestClient, params: dict[str, str], expected: list[str]) -> None:
        assert subjects(viewer, **params) == expected

    def test_pages(self, viewer: TestClient) -> None:
        second = page(viewer, page=2, page_size=2)

        assert [t["subject"] for t in second["items"]] == ALL[2:4]
        assert (second["total"], second["page"], second["page_size"]) == (5, 2, 2)
        beyond = page(viewer, page=4, page_size=2)
        assert (beyond["items"], beyond["total"]) == ([], 5)

    def test_total_follows_the_filters(self, viewer: TestClient) -> None:
        assert page(viewer, category="demo", page_size=1)["total"] == 2


@pytest.mark.usefixtures("groups")
class TestSearch:
    def test_matches_subject_sender_and_summary_but_not_the_body(
        self, viewer: TestClient, db_session: Session
    ) -> None:
        demo = thread_of(db_session, "<d@x>")
        db_session.execute(
            update(Message).where(Message.rfc_message_id == "<d@x>").values(from_name="Pat Buyer")
        )
        db_session.execute(
            update(Classification)
            .where(Classification.thread_id == demo)
            .values(summary_en="A private demonstration.", summary_zh="单独演示。")
        )

        assert subjects(viewer, q="inquiry") == ["Inquiry"]
        assert subjects(viewer, q="Pat Buyer") == ["Demo"]
        assert subjects(viewer, q="alice@example.com") == ["Quote"]
        assert subjects(viewer, q="单独演示") == ["Demo"]
        assert subjects(viewer, q="SSO") == []
        assert subjects(viewer, q="Do you support") == []
        assert subjects(viewer, q="   ") == ALL
        assert subjects(viewer, q="%") == []
        assert subjects(viewer, q="inquiry", priority="low") == []


@pytest.mark.usefixtures("groups")
class TestSort:
    def test_oldest_customer_mail_first(self, viewer: TestClient) -> None:
        assert subjects(viewer, sort="last_customer_message_at", order="asc") == ALL[::-1]

    def test_priority(self, viewer: TestClient) -> None:
        # Quote is high and demos are low; ties keep the latest customer mail first.
        assert subjects(viewer, sort="priority") == [
            "Quote",
            "Inquiry",
            "Old quote",
            "Demo elsewhere",
            "Demo",
        ]
        assert subjects(viewer, sort="priority", order="asc") == [
            "Demo elsewhere",
            "Demo",
            "Inquiry",
            "Old quote",
            "Quote",
        ]

    def test_confidence_leaves_unclassified_last(
        self, viewer: TestClient, db_session: Session
    ) -> None:
        for rfc_id, confidence in [("<d@x>", 0.4), ("<q@x>", 0.6)]:
            db_session.execute(
                update(Classification)
                .where(Classification.thread_id == thread_of(db_session, rfc_id))
                .values(confidence=confidence)
            )
        prepare(db_session, msg("<p@x>", at(2, 17), subject="Pending"))

        assert subjects(viewer, sort="confidence", order="asc") == [
            "Demo",
            "Quote",
            "Demo elsewhere",
            "Inquiry",
            "Old quote",
            "Pending",
        ]
        assert subjects(viewer, sort="confidence")[-1] == "Pending"

    def test_sorts_before_paging(self, viewer: TestClient) -> None:
        assert subjects(viewer, sort="priority", page=1, page_size=1) == ["Quote"]


class TestPending:
    def test_listed_as_unclassified_medium(self, viewer: TestClient, db_session: Session) -> None:
        db_session.add(MailGroup(address=SALES, name="Sales"))
        db_session.flush()
        prepare(
            db_session,
            msg("<p@x>", at(3, 9), subject="Pending", from_name="Pat Buyer", to_addresses=[SALES]),
        )

        (item,) = page(viewer)["items"]

        assert (item["category"], item["category_name"], item["priority"]) == (
            "unclassified",
            "Unclassified",
            "medium",
        )
        assert (item["pending"], item["needs_review"], item["confidence"]) == (True, False, None)
        assert item["customer"] == "Pat Buyer"
        assert subjects(viewer, category="unclassified") == ["Pending"]
        assert subjects(viewer, priority="medium") == ["Pending"]
        assert subjects(viewer, needs_review="false") == ["Pending"]


class TestInvalidQuery:
    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"category": "billing"}, "query.category.0"),
            ({"priority": "urgent"}, "query.priority.0"),
            ({"status": "closed"}, "query.status.0"),
            ({"page": "0"}, "query.page"),
            ({"page_size": "101"}, "query.page_size"),
            ({"date_from": "yesterday"}, "query.date_from"),
            ({"sort": "subject"}, "query.sort"),
            ({"order": "up"}, "query.order"),
        ],
    )
    def test_rejected(self, viewer: TestClient, params: dict[str, str], field: str) -> None:
        response = viewer.get("/api/threads", params=params)

        assert response.status_code == 422
        assert [d["field"] for d in response.json()["error"]["details"]] == [field]

    def test_dates_out_of_order(self, viewer: TestClient) -> None:
        response = viewer.get(
            "/api/threads", params={"date_from": "2026-11-02", "date_to": "2026-11-01"}
        )

        assert response.status_code == 422
        assert response.json()["error"] == {
            "code": "validation_failed",
            "details": [{"field": "query.date_to", "code": "before_date_from"}],
        }

    def test_unknown_group(self, viewer: TestClient) -> None:
        assert viewer.get("/api/threads", params={"group_id": 999999}).status_code == 404


@pytest.mark.usefixtures("groups")
class TestDetail:
    def test_messages_and_model_output(self, viewer: TestClient, db_session: Session) -> None:
        thread_id = thread_of(db_session, "<i@x>")

        response = viewer.get(f"/api/threads/{thread_id}")

        assert response.status_code == 200
        body = response.json()
        assert (body["id"], body["subject"], body["category"], body["message_count"]) == (
            thread_id,
            "Inquiry",
            "inquiry",
            2,
        )
        assert body["first_message_at"] == "2026-11-02T03:00:00Z"
        assert body["claimed_at"] is None
        first, second = body["messages"]
        assert first["rfc_message_id"] == "<i@x>"
        assert first["body_text"].startswith("Do you support SSO?")
        assert first["cleaned_body"] == "Do you support SSO?"
        assert first["sender_kind"] == "customer"
        assert [g["address"] for g in first["groups"]] == [SALES]
        assert [g["address"] for g in second["groups"]] == [SUPPORT]
        assert first["exclusion"] is None
        assert body["category_scores"] == []
        assert body["classification"] == {
            "confidence": 0.9,
            "is_marketing": False,
            "customer": "Contoso",
            "ask": "A quote",
            "signals": [],
            "review_reasons": [],
            "source": "live",
            "locked_fields": [],
            "effective_config_id": None,
            "effective_config_hash": None,
            "examples_used": [],
            "updated_at": body["classification"]["updated_at"],
        }

    def test_list_and_detail_return_the_same_category_probabilities(
        self, viewer: TestClient, db_session: Session
    ) -> None:
        thread_id = thread_of(db_session, "<i@x>")
        scores = [
            {"code": "inquiry", "probability": 0.75},
            {"code": "demo", "probability": 0.15},
            {"code": "quote_new", "probability": 0.07},
            {"code": "quote_extend", "probability": 0.03},
        ]
        db_session.execute(
            update(Classification)
            .where(Classification.thread_id == thread_id)
            .values(confidence=0.75, category_scores=scores)
        )

        response = viewer.get(f"/api/threads/{thread_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["confidence"] == 0.75
        assert body["category_scores"] == scores
        item = next(item for item in page(viewer)["items"] if item["id"] == thread_id)
        assert item["category_scores"] == scores
        assert item["confidence"] == 0.75

    def test_includes_internal_replies(self, viewer: TestClient, db_session: Session) -> None:
        body = viewer.get(f"/api/threads/{thread_of(db_session, '<q@x>')}").json()

        assert [m["sender_kind"] for m in body["messages"]] == ["customer", "internal"]
        assert body["status"] == "replied"

    def test_shows_why_mail_was_excluded(self, viewer: TestClient, db_session: Session) -> None:
        body = viewer.get(f"/api/threads/{thread_of(db_session, '<a@x>')}").json()

        (message,) = body["messages"]
        assert message["exclusion"]["kind"] == "system_notification"
        assert message["exclusion"]["source"] == "live"
        assert message["exclusion"]["rule"]
        assert body["last_customer_message_at"] is None
        assert body["pending"] is True and body["classification"] is None

    def test_unknown_thread(self, viewer: TestClient) -> None:
        response = viewer.get("/api/threads/999999")

        assert response.status_code == 404
        assert response.json() == {"error": {"code": "not_found"}}


class TestAccess:
    @pytest.mark.parametrize("path", ["/api/threads", "/api/threads/1"])
    def test_requires_sign_in(self, api: TestClient, path: str) -> None:
        response = api.get(path)

        assert response.status_code == 401
        assert response.json() == {"error": {"code": "unauthorized"}}

    def test_admin_reads_too(self, api: TestClient, db_session: Session) -> None:
        sign_in(api, db_session, UserRole.ADMIN)

        assert page(api)["total"] == 0
