from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.delivery import SendError
from app.digest.content import DigestScope
from app.digest.daily import build_daily_digest
from app.digest.periods import previous_business_day, previous_week_start
from app.digest.weekly import build_weekly_digest
from app.models import Category, Digest, MailGroup, RecipientRule, Thread
from app.models.enums import DigestPeriod, DigestStatus, Priority, UserRole
from tests.api_utils import DAY, SALES, seed_threads, sign_in, thread_of
from tests.test_digest_issue import ALICE, BOB, Memory, issue, rule, send

TZ = ZoneInfo("Asia/Shanghai")
CAROL = "carol@example.com"


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    return seed_threads(db_session)


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.VIEWER)
    return api


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


@pytest.fixture
def rules(db_session: Session, groups: dict[str, MailGroup]) -> dict[str, RecipientRule]:
    return {
        "sales": rule(db_session, name="Sales daily", mail_group_id=groups[SALES].id),
        "everyone": rule(db_session, name="Everyone daily", recipients=[CAROL]),
        "weekly": rule(db_session, name="Weekly", period=DigestPeriod.WEEKLY),
    }


@pytest.fixture
def sent(
    db_session: Session, factory: sessionmaker[Session], rules: dict[str, RecipientRule]
) -> None:
    """Daily digests of 1 and 2 November for both daily rules, all sent."""
    issue(db_session, 1)
    issue(db_session, 2)
    send(factory, Memory())
    db_session.expire_all()


def get(api: TestClient, path: str, **params: Any) -> Any:
    response = api.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def category_id(session: Session, code: str) -> int:
    return session.scalars(select(Category.id).where(Category.code == code)).one()


def digest_of(session: Session, rule: RecipientRule, revision: int = 1) -> Digest:
    session.expire_all()
    return session.scalars(
        select(Digest)
        .where(Digest.recipient_rule_id == rule.id, Digest.revision == revision)
        .order_by(Digest.period_start.desc())
    ).first() or pytest.fail("no digest")


@pytest.mark.usefixtures("groups")
class TestDailyView:
    def test_matches_the_digest_builder(self, viewer: TestClient, db_session: Session) -> None:
        body = get(viewer, "/api/digests/daily", date="2026-11-02")
        from app.access import load_access
        from app.models import AppUser

        viewer_user = db_session.scalars(
            select(AppUser).where(AppUser.email == "viewer@example.com")
        ).one()
        expected = build_daily_digest(
            db_session, DAY, tz=TZ, access=load_access(db_session, viewer_user)
        )

        assert body == expected.model_dump(mode="json")
        assert body["total"] == expected.total
        assert [s["priority"] for s in body["sections"]] == ["high", "medium", "low"]

    def test_scoped_like_a_rule(
        self, viewer: TestClient, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        sales = groups[SALES].id

        body = get(
            viewer, "/api/digests/daily", date="2026-11-02", group_id=sales, category="inquiry"
        )

        scope = DigestScope(mail_group_id=sales, category_id=category_id(db_session, "inquiry"))
        expected = build_daily_digest(db_session, DAY, tz=TZ, scope=scope)
        assert body == expected.model_dump(mode="json")
        assert body["scope"]["group"]["address"] == SALES
        assert body["total"] == 1

    def test_priority_narrows_the_sections_only(self, viewer: TestClient) -> None:
        body = get(viewer, "/api/digests/daily", date="2026-11-02", priority=["high", "low"])

        assert [s["priority"] for s in body["sections"]] == ["high", "low"]
        assert body["total"] == 4

    def test_defaults_to_yesterday(self, viewer: TestClient) -> None:
        body = get(viewer, "/api/digests/daily")

        assert body["business_date"] == previous_business_day(datetime.now(UTC), TZ).isoformat()

    def test_unknown_group(self, viewer: TestClient) -> None:
        assert viewer.get("/api/digests/daily", params={"group_id": 999999}).status_code == 404

    def test_unknown_category(self, viewer: TestClient) -> None:
        response = viewer.get("/api/digests/daily", params={"category": "billing"})

        assert response.status_code == 422
        assert response.json()["error"]["details"][0]["field"] == "query.category"


@pytest.mark.usefixtures("groups")
class TestWeeklyView:
    def test_matches_the_digest_builder(self, viewer: TestClient, db_session: Session) -> None:
        body = get(viewer, "/api/digests/weekly", week="2026-10-26")

        expected = build_weekly_digest(db_session, date(2026, 10, 26), tz=TZ)
        assert body == expected.model_dump(mode="json")

    def test_scoped(
        self, viewer: TestClient, db_session: Session, groups: dict[str, MailGroup]
    ) -> None:
        body = get(viewer, "/api/digests/weekly", week="2026-11-02", group_id=groups[SALES].id)

        scope = DigestScope(mail_group_id=groups[SALES].id)
        expected = build_weekly_digest(db_session, DAY, tz=TZ, scope=scope)
        assert body == expected.model_dump(mode="json")

    def test_priority_narrows_the_unreplied_list_only(
        self, viewer: TestClient, db_session: Session
    ) -> None:
        waiting = db_session.get_one(Thread, thread_of(db_session, "<o@x>"))
        assert waiting.classification is not None
        waiting.classification.priority = Priority.HIGH
        db_session.flush()
        everything = get(viewer, "/api/digests/weekly", week="2026-11-02")
        assert [i["subject"] for i in everything["unreplied_high"]] == ["Old quote"]

        high = get(viewer, "/api/digests/weekly", week="2026-11-02", priority=["high"])
        others = get(viewer, "/api/digests/weekly", week="2026-11-02", priority=["medium", "low"])

        assert high == everything
        assert others["unreplied_high"] == []
        assert others["category_counts"] == everything["category_counts"]
        assert others["total"] == everything["total"]

    def test_unknown_priority(self, viewer: TestClient) -> None:
        response = viewer.get("/api/digests/weekly", params={"priority": "urgent"})

        assert response.status_code == 422
        assert response.json()["error"]["details"][0]["field"] == "query.priority.0"

    def test_week_starts_on_a_monday(self, viewer: TestClient) -> None:
        response = viewer.get("/api/digests/weekly", params={"week": "2026-11-03"})

        assert response.status_code == 422
        assert response.json()["error"]["details"] == [
            {"field": "query.week", "code": "not_monday"}
        ]

    def test_defaults_to_last_week(self, viewer: TestClient) -> None:
        body = get(viewer, "/api/digests/weekly")

        assert body["week_start"] == previous_week_start(datetime.now(UTC), TZ).isoformat()


@pytest.mark.usefixtures("sent")
class TestIssued:
    def test_lists_newest_period_first_with_deliveries(
        self, admin: TestClient, rules: dict[str, RecipientRule]
    ) -> None:
        body = get(admin, "/api/digests")

        assert body["total"] == 4
        assert [(d["business_date"], d["rule"]["name"]) for d in body["items"]] == [
            ("2026-11-02", "Sales daily"),
            ("2026-11-02", "Everyone daily"),
            ("2026-11-01", "Sales daily"),
            ("2026-11-01", "Everyone daily"),
        ]
        first = body["items"][0]
        assert first["rule"] == {"id": rules["sales"].id, "name": "Sales daily"}
        assert (first["period"], first["revision"], first["status"]) == ("daily", 1, "sent")
        assert first["period_start"] == "2026-11-01T16:00:00Z"
        assert first["subject"] and first["finalized_at"] and first["sent_at"]
        assert [(d["recipient"], d["status"], d["attempts"]) for d in first["deliveries"]] == [
            (ALICE, "sent", 1),
            (BOB, "sent", 1),
        ]
        assert first["deliveries"][0]["provider_message_id"].startswith("memory-")

    def test_filters(self, admin: TestClient, rules: dict[str, RecipientRule]) -> None:
        def names(**params: Any) -> list[tuple[str, str]]:
            items = get(admin, "/api/digests", **params)["items"]
            return [(d["business_date"], d["rule"]["name"]) for d in items]

        assert names(rule_id=rules["everyone"].id) == [
            ("2026-11-02", "Everyone daily"),
            ("2026-11-01", "Everyone daily"),
        ]
        assert names(date_from="2026-11-01", date_to="2026-11-01") == [
            ("2026-11-01", "Sales daily"),
            ("2026-11-01", "Everyone daily"),
        ]
        assert names(status="failed") == []
        assert names(status=["sent", "failed"], period="daily", page_size=1) == [
            ("2026-11-02", "Sales daily")
        ]
        assert names(period="weekly") == []

    def test_weekly_issue(self, admin: TestClient, db_session: Session) -> None:
        issue(db_session, 2, period=DigestPeriod.WEEKLY)

        (weekly,) = get(admin, "/api/digests", period="weekly")["items"]

        assert (weekly["business_date"], weekly["status"]) == ("2026-11-02", "finalized")
        assert {d["status"] for d in weekly["deliveries"]} == {"pending"}

    def test_detail_is_what_was_sent(
        self, admin: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        digest = digest_of(db_session, rules["sales"])

        body = get(admin, f"/api/digests/{digest.id}")

        assert body["content"] == digest.content
        assert (body["subject"], body["body_html"], body["body_text"]) == (
            digest.subject,
            digest.body_html,
            digest.body_text,
        )
        assert body["rule_snapshot"]["mail_group"]["address"] == SALES
        assert len(body["deliveries"]) == 2

    def test_unknown_digest(self, admin: TestClient) -> None:
        response = admin.get("/api/digests/999999")

        assert response.status_code == 404


@pytest.mark.usefixtures("sent")
class TestResend:
    def resend(self, api: TestClient, digest: Digest) -> Any:
        return api.post(f"/api/digests/{digest.id}/resend")

    def test_finalizes_a_new_revision_for_the_worker(
        self,
        admin: TestClient,
        db_session: Session,
        factory: sessionmaker[Session],
        rules: dict[str, RecipientRule],
    ) -> None:
        old = digest_of(db_session, rules["sales"])

        response = self.resend(admin, old)

        assert response.status_code == 202
        body = response.json()
        assert (body["revision"], body["status"], body["business_date"]) == (
            2,
            "finalized",
            "2026-11-02",
        )
        assert [(d["recipient"], d["status"], d["attempts"]) for d in body["deliveries"]] == [
            (ALICE, "pending", 0),
            (BOB, "pending", 0),
        ]
        new = digest_of(db_session, rules["sales"], revision=2)
        assert new.id == body["id"]
        assert (new.period_start, new.period_end) == (old.period_start, old.period_end)
        assert new.content is not None and new.content["total"] == old.content["total"]

        sender = Memory()
        send(factory, sender)
        assert digest_of(db_session, rules["sales"], revision=2).status is DigestStatus.SENT
        assert sorted(m.recipient for m in sender.sent) == [ALICE, BOB]
        assert digest_of(db_session, rules["sales"]).status is DigestStatus.SENT

    def test_uses_the_current_rule(
        self, admin: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        rules["sales"].recipients = [CAROL]
        db_session.flush()

        body = self.resend(admin, digest_of(db_session, rules["sales"])).json()

        assert [d["recipient"] for d in body["deliveries"]] == [CAROL]

    def test_only_the_latest_revision(
        self, admin: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        old = digest_of(db_session, rules["sales"])
        assert self.resend(admin, old).status_code == 202

        response = self.resend(admin, old)

        assert response.status_code == 409
        assert response.json()["error"] == {
            "code": "conflict",
            "details": [{"code": "not_latest_revision"}],
        }

    def test_not_while_sending(
        self, admin: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        assert self.resend(admin, digest_of(db_session, rules["sales"])).status_code == 202

        response = self.resend(admin, digest_of(db_session, rules["sales"], revision=2))

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "digest_in_progress"}]

    def test_a_failed_digest_can_be_resent(
        self,
        admin: TestClient,
        db_session: Session,
        factory: sessionmaker[Session],
        rules: dict[str, RecipientRule],
    ) -> None:
        issue(db_session, 3)
        failing = Memory()
        failing.failures[CAROL] = [SendError("bad_address", retryable=False)]
        send(factory, failing)
        failed = digest_of(db_session, rules["everyone"])
        assert failed.status is DigestStatus.FAILED

        response = self.resend(admin, failed)

        assert response.status_code == 202
        assert response.json()["revision"] == 2

    def test_not_for_a_disabled_rule(
        self, admin: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        rules["sales"].enabled = False
        db_session.flush()

        response = self.resend(admin, digest_of(db_session, rules["sales"]))

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "rule_inactive"}]

    def test_weekly(
        self,
        admin: TestClient,
        db_session: Session,
        factory: sessionmaker[Session],
        rules: dict[str, RecipientRule],
    ) -> None:
        issue(db_session, 2, period=DigestPeriod.WEEKLY)
        send(factory, Memory())

        body = self.resend(admin, digest_of(db_session, rules["weekly"])).json()

        assert (body["period"], body["business_date"], body["revision"]) == (
            "weekly",
            "2026-11-02",
            2,
        )

    def test_viewers_cannot_resend(
        self, viewer: TestClient, db_session: Session, rules: dict[str, RecipientRule]
    ) -> None:
        response = self.resend(viewer, digest_of(db_session, rules["sales"]))
        issued = digest_of(db_session, rules["sales"])

        assert response.status_code == 403
        assert viewer.get(f"/api/digests/{issued.id}").status_code == 403
        assert digest_of(db_session, rules["sales"], revision=1).revision == 1
        assert db_session.scalar(select(Digest).where(Digest.revision == 2)) is None

    def test_unknown_digest(self, admin: TestClient) -> None:
        assert admin.post("/api/digests/999999/resend").status_code == 404


class TestAccess:
    @pytest.mark.parametrize(
        "path", ["/api/digests", "/api/digests/1", "/api/digests/daily", "/api/digests/weekly"]
    )
    def test_requires_sign_in(self, api: TestClient, path: str) -> None:
        assert api.get(path).status_code == 401
