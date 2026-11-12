from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.digest.content import DigestScope
from app.digest.daily import build_daily_digest
from app.digest.periods import business_date
from app.models import MailGroup
from app.models.enums import CategoryCode, UserRole
from tests.api_utils import DAY, SALES, SUPPORT, seed_threads, sign_in
from tests.test_classify import prepare
from tests.test_threads import at, msg

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    return seed_threads(db_session)


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.VIEWER)
    return api


def get(api: TestClient, **params: Any) -> dict[str, Any]:
    response = api.get("/api/overview", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def categories(body: dict[str, Any]) -> dict[str, int]:
    return {c["category"]: c["count"] for c in body["categories"] if c["count"]}


def priorities(body: dict[str, Any]) -> dict[str, int]:
    return {p["priority"]: p["count"] for p in body["priorities"]}


@pytest.mark.usefixtures("groups")
class TestDay:
    def test_counts_every_group(self, viewer: TestClient) -> None:
        body = get(viewer, date="2026-11-02")

        assert (body["date"], body["timezone"], body["group"]) == (
            "2026-11-02",
            "Asia/Shanghai",
            None,
        )
        assert body["total"] == 5
        assert categories(body) == {"quote_extend": 1, "quote_new": 1, "demo": 2, "inquiry": 1}
        assert priorities(body) == {"high": 1, "medium": 2, "low": 2}
        assert body["excluded"] == {"marketing": 0, "system_notifications": 2}

    def test_lists_every_category_and_priority(self, viewer: TestClient) -> None:
        body = get(viewer, date="2026-11-02")

        assert [c["category"] for c in body["categories"]] == [c.value for c in CategoryCode]
        assert body["categories"][-1] == {
            "category": "unclassified",
            "name": "Unclassified",
            "count": 0,
        }
        assert [p["priority"] for p in body["priorities"]] == ["high", "medium", "low"]

    def test_one_group(self, viewer: TestClient, groups: dict[str, MailGroup]) -> None:
        sales = groups[SALES]

        body = get(viewer, date="2026-11-02", group_id=sales.id)

        assert body["group"] == {"id": sales.id, "address": SALES, "name": "Sales"}
        assert categories(body) == {"quote_extend": 1, "quote_new": 1, "inquiry": 1}
        assert body["excluded"]["system_notifications"] == 1

    def test_a_thread_counts_in_every_group_it_reached(
        self, viewer: TestClient, groups: dict[str, MailGroup]
    ) -> None:
        support = get(viewer, date="2026-11-02", group_id=groups[SUPPORT].id)

        assert categories(support) == {"demo": 1, "inquiry": 1}

    def test_a_thread_counts_on_every_day_with_customer_mail(self, viewer: TestClient) -> None:
        body = get(viewer, date="2026-11-01")

        assert categories(body) == {"quote_extend": 1}
        assert body["excluded"]["system_notifications"] == 1

    def test_empty_day(self, viewer: TestClient) -> None:
        body = get(viewer, date="2026-10-01")

        assert body["total"] == 0
        assert categories(body) == {}
        assert priorities(body) == {"high": 0, "medium": 0, "low": 0}

    @pytest.mark.parametrize("day", [date(2026, 11, 1), DAY])
    @pytest.mark.parametrize("group", [None, SALES, SUPPORT])
    def test_matches_the_daily_digest(
        self,
        viewer: TestClient,
        db_session: Session,
        groups: dict[str, MailGroup],
        day: date,
        group: str | None,
    ) -> None:
        group_id = groups[group].id if group else None
        params: dict[str, Any] = {"date": day.isoformat()}
        if group_id is not None:
            params["group_id"] = group_id

        body = get(viewer, **params)
        digest = build_daily_digest(
            db_session, day, tz=TZ, scope=DigestScope(mail_group_id=group_id)
        )

        assert body["total"] == digest.total
        assert body["categories"] == [c.model_dump(mode="json") for c in digest.category_counts]
        assert body["excluded"] == digest.excluded.model_dump()
        in_digest = Counter(i.priority.value for i in digest.items)
        assert priorities(body) == {p: in_digest[p] for p in ("high", "medium", "low")}


@pytest.mark.usefixtures("groups")
class TestTrend:
    def test_covers_fourteen_days_up_to_the_date(self, viewer: TestClient) -> None:
        trend = get(viewer, date="2026-11-03")["trend"]

        assert [p["date"] for p in trend] == [
            (date(2026, 10, 21) + timedelta(days=n)).isoformat() for n in range(14)
        ]
        by_date = {p["date"]: p for p in trend}
        assert by_date["2026-11-01"] == {
            "date": "2026-11-01",
            "total": 1,
            "high": 0,
            "medium": 1,
            "low": 0,
            "excluded": 1,
        }
        assert by_date["2026-11-02"] == {
            "date": "2026-11-02",
            "total": 5,
            "high": 1,
            "medium": 2,
            "low": 2,
            "excluded": 2,
        }
        assert by_date["2026-11-03"]["total"] == 0

    def test_ends_with_the_day_counts(self, viewer: TestClient) -> None:
        body = get(viewer, date="2026-11-02")

        last = body["trend"][-1]
        assert last["date"] == "2026-11-02"
        assert last["total"] == body["total"]
        assert last["excluded"] == sum(body["excluded"].values())

    def test_follows_the_group(self, viewer: TestClient, groups: dict[str, MailGroup]) -> None:
        trend = get(viewer, date="2026-11-02", group_id=groups[SUPPORT].id)["trend"]

        assert [(p["date"], p["total"], p["excluded"]) for p in trend[-2:]] == [
            ("2026-11-01", 0, 0),
            ("2026-11-02", 2, 1),
        ]

    def test_leaves_out_mail_after_the_date(self, viewer: TestClient) -> None:
        trend = get(viewer, date="2026-11-01")["trend"]

        assert sum(p["total"] for p in trend) == 1


class TestRequest:
    def test_pending_threads_count_as_unclassified_medium(
        self, viewer: TestClient, db_session: Session
    ) -> None:
        prepare(db_session, msg("<p@x>", at(2, 9), subject="Pending"))

        body = get(viewer, date="2026-11-02")

        assert categories(body) == {"unclassified": 1}
        assert priorities(body) == {"high": 0, "medium": 1, "low": 0}

    def test_date_defaults_to_today_in_the_configured_timezone(self, viewer: TestClient) -> None:
        body = get(viewer)

        assert body["date"] == business_date(datetime.now(UTC), TZ).isoformat()

    def test_unknown_group(self, viewer: TestClient) -> None:
        response = viewer.get("/api/overview", params={"group_id": 999999})

        assert response.status_code == 404
        assert response.json() == {"error": {"code": "not_found"}}

    @pytest.mark.parametrize(
        ("params", "field"),
        [({"date": "2026-13-01"}, "query.date"), ({"group_id": "0"}, "query.group_id")],
    )
    def test_invalid_query(self, viewer: TestClient, params: dict[str, str], field: str) -> None:
        response = viewer.get("/api/overview", params=params)

        assert response.status_code == 422
        assert [d["field"] for d in response.json()["error"]["details"]] == [field]

    def test_requires_sign_in(self, api: TestClient) -> None:
        assert api.get("/api/overview").status_code == 401
