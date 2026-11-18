from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models import Exclusion, FilterEntry, MailGroup, Message, Thread
from app.models.enums import ExclusionKind, FilterAction, FilterTarget, UserRole
from app.pipeline.classify import threads_to_classify
from app.pipeline.run import PipelineConfig, prepare_messages
from tests.api_utils import SALES, SUPPORT, seed_threads, sign_in
from tests.test_classify import prepare
from tests.test_threads import at, msg

BULK = {"list-unsubscribe": ["<https://news.example/u>"], "precedence": ["bulk"]}
# The bounce in the shared threads keeps the default subject.
BOUNCE = "Quote request"


def ad(message_id: str, hour: int, sender: str, **fields: Any) -> Any:
    return msg(
        message_id,
        at(2, hour),
        subject=f"Offer {message_id}",
        from_address=sender,
        to_addresses=[SALES],
        headers=BULK,
        body_text="Big savings this week.",
        **fields,
    )


@pytest.fixture
def groups(db_session: Session) -> dict[str, MailGroup]:
    """The shared threads plus four ads on 2 November, all to sales."""
    groups = seed_threads(db_session)
    prepare(
        db_session,
        ad("<n1@x>", 17, "news@promo.example"),
        ad("<n2@x>", 18, "news@promo.example"),
        ad("<s1@x>", 19, "deals@shop.promo.example"),
        ad("<e1@x>", 20, "offers@else.example"),
    )
    return groups


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.VIEWER)
    return api


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def listed(api: TestClient, **params: Any) -> list[str]:
    response = api.get("/api/exclusions", params=params)
    assert response.status_code == 200, response.text
    return [e["message"]["subject"] or "" for e in response.json()["items"]]


def exclusion_of(session: Session, rfc_message_id: str) -> Exclusion | None:
    session.expire_all()
    return session.scalar(
        select(Exclusion).join(Message).where(Message.rfc_message_id == rfc_message_id)
    )


def excluded_id(session: Session, rfc_message_id: str) -> int:
    found = exclusion_of(session, rfc_message_id)
    assert found is not None
    return found.id


def message(session: Session, rfc_message_id: str) -> Message:
    return session.scalars(select(Message).where(Message.rfc_message_id == rfc_message_id)).one()


@pytest.mark.usefixtures("groups")
class TestList:
    def test_latest_first(self, admin: TestClient) -> None:
        assert listed(admin) == [
            "Offer <e1@x>",
            "Offer <s1@x>",
            "Offer <n2@x>",
            "Offer <n1@x>",
            BOUNCE,
            "Automatic reply: away",
            "Automatic reply: away",
        ]

    def test_item(self, admin: TestClient, db_session: Session, groups: dict) -> None:
        item = admin.get("/api/exclusions", params={"page_size": 1}).json()["items"][0]
        e1 = message(db_session, "<e1@x>")

        assert item == {
            "id": excluded_id(db_session, "<e1@x>"),
            "kind": "marketing",
            "rule": "list_unsubscribe_bulk",
            "detail": "list-unsubscribe + precedence: bulk",
            "source": "live",
            "created_at": item["created_at"],
            "message": {
                "id": e1.id,
                "thread_id": e1.thread_id,
                "subject": "Offer <e1@x>",
                "from_address": "offers@else.example",
                "from_name": None,
                "internal_date": "2026-11-02T12:00:00Z",
                "groups": [{"id": groups[SALES].id, "address": SALES, "name": "Sales"}],
            },
        }

    def test_kind(self, admin: TestClient) -> None:
        assert len(listed(admin, kind="marketing")) == 4
        assert listed(admin, kind="system_notification") == [
            BOUNCE,
            "Automatic reply: away",
            "Automatic reply: away",
        ]

    def test_group(self, admin: TestClient, groups: dict[str, MailGroup]) -> None:
        assert listed(admin, group_id=groups[SUPPORT].id) == [BOUNCE]
        assert len(listed(admin, group_id=groups[SALES].id)) == 6

    def test_dates(self, admin: TestClient) -> None:
        assert listed(admin, date_to="2026-11-01") == ["Automatic reply: away"]
        assert len(listed(admin, date_from="2026-11-02", date_to="2026-11-02")) == 6

    def test_matches_the_overview(self, admin: TestClient, groups: dict[str, MailGroup]) -> None:
        for group in (None, SALES, SUPPORT):
            params: dict[str, Any] = {"date": "2026-11-02"}
            if group:
                params["group_id"] = groups[group].id
            excluded = admin.get("/api/overview", params=params).json()["excluded"]
            filters = {k: v for k, v in params.items() if k != "date"}
            body = admin.get(
                "/api/exclusions",
                params=filters | {"date_from": "2026-11-02", "date_to": "2026-11-02"},
            ).json()
            assert body["total"] == sum(excluded.values())

    def test_invalid_query(self, admin: TestClient) -> None:
        response = admin.get("/api/exclusions", params={"kind": "spam"})

        assert response.status_code == 422


@pytest.mark.usefixtures("groups")
class TestRestore:
    def test_keeps_the_mail_and_classifies_its_thread_again(
        self, admin: TestClient, db_session: Session
    ) -> None:
        response = admin.post(f"/api/exclusions/{excluded_id(db_session, '<e1@x>')}/restore")

        assert response.status_code == 200
        e1 = message(db_session, "<e1@x>")
        assert response.json() == {"message_ids": [e1.id], "thread_ids": [e1.thread_id]}
        assert exclusion_of(db_session, "<e1@x>") is None
        assert e1.cleaned_body == "Big savings this week."
        thread = db_session.get_one(Thread, e1.thread_id)
        assert thread.last_customer_message_at == e1.internal_date
        assert e1.thread_id in threads_to_classify(db_session)
        assert "Offer <e1@x>" not in listed(admin)

    def test_a_system_notification(self, admin: TestClient, db_session: Session) -> None:
        response = admin.post(f"/api/exclusions/{excluded_id(db_session, '<a@x>')}/restore")

        assert response.status_code == 200
        assert exclusion_of(db_session, "<a@x>") is None

    def test_other_mail_stays_excluded(self, admin: TestClient, db_session: Session) -> None:
        admin.post(f"/api/exclusions/{excluded_id(db_session, '<n1@x>')}/restore")

        assert exclusion_of(db_session, "<n2@x>") is not None
        assert db_session.scalar(select(FilterEntry)) is None

    def test_unknown_or_already_restored(self, admin: TestClient, db_session: Session) -> None:
        path = f"/api/exclusions/{excluded_id(db_session, '<e1@x>')}/restore"
        assert admin.post(path).status_code == 200

        response = admin.post(path)

        assert response.status_code == 404
        assert response.json() == {"error": {"code": "not_found"}}

    def test_viewers_cannot_restore(self, viewer: TestClient, db_session: Session) -> None:
        response = viewer.post(f"/api/exclusions/{excluded_id(db_session, '<e1@x>')}/restore")

        assert response.status_code == 403
        assert viewer.get("/api/exclusions").status_code == 403
        assert exclusion_of(db_session, "<e1@x>") is not None


@pytest.mark.usefixtures("groups")
class TestAllow:
    def allow(self, api: TestClient, session: Session, rfc_message_id: str, target: str) -> Any:
        return api.post(
            f"/api/exclusions/{excluded_id(session, rfc_message_id)}/allow",
            json={"target": target},
        )

    def test_sender(self, admin: TestClient, db_session: Session) -> None:
        response = self.allow(admin, db_session, "<n1@x>", "sender")

        assert response.status_code == 200
        body = response.json()
        ids = [message(db_session, "<n1@x>").id]
        assert body["message_ids"] == ids
        assert len(body["thread_ids"]) == 1
        assert body["created"] is True
        assert {k: body["entry"][k] for k in ("action", "target", "value")} == {
            "action": "allow",
            "target": "sender",
            "value": "news@promo.example",
        }
        entry = db_session.scalars(select(FilterEntry)).one()
        assert entry.created_by_id is not None
        assert exclusion_of(db_session, "<s1@x>") is not None
        assert exclusion_of(db_session, "<e1@x>") is not None

    def test_domain_covers_subdomains(self, admin: TestClient, db_session: Session) -> None:
        body = self.allow(admin, db_session, "<n1@x>", "domain").json()

        assert body["entry"]["value"] == "promo.example"
        assert len(body["message_ids"]) == 1
        assert exclusion_of(db_session, "<s1@x>") is not None
        assert exclusion_of(db_session, "<e1@x>") is not None

    def test_entry_already_stored(self, admin: TestClient, db_session: Session) -> None:
        db_session.add(
            FilterEntry(action=FilterAction.ALLOW, target=FilterTarget.DOMAIN, value="else.example")
        )
        db_session.flush()

        body = self.allow(admin, db_session, "<e1@x>", "domain").json()

        assert body["created"] is False
        assert len(db_session.scalars(select(FilterEntry)).all()) == 1
        assert exclusion_of(db_session, "<e1@x>") is None

    def test_candidate_does_not_allow_future_mail_from_the_sender(
        self, admin: TestClient, db_session: Session
    ) -> None:
        self.allow(admin, db_session, "<n1@x>", "sender")
        factory = sessionmaker(
            bind=db_session.connection(), join_transaction_mode="create_savepoint"
        )
        config = PipelineConfig.from_settings(
            Settings(_env_file=None, company_domains=["example.com"])
        )

        report = prepare_messages(
            factory,
            [ad("<n3@x>", 21, "news@promo.example"), ad("<e2@x>", 22, "offers@else.example")],
            config=config,
        )

        assert report.filters.allowed["allowed_sender"] == 0
        assert exclusion_of(db_session, "<n3@x>") is not None
        assert exclusion_of(db_session, "<e2@x>") is not None

    def test_not_for_system_notifications(self, admin: TestClient, db_session: Session) -> None:
        response = self.allow(admin, db_session, "<a@x>", "sender")

        assert response.status_code == 409
        assert response.json()["error"]["details"] == [{"code": "not_marketing"}]
        assert db_session.scalar(select(FilterEntry)) is None
        assert exclusion_of(db_session, "<a@x>") is not None

    @pytest.mark.parametrize("body", [{"target": "keyword"}, {}, {"target": "sender", "x": 1}])
    def test_invalid_body(
        self, admin: TestClient, db_session: Session, body: dict[str, Any]
    ) -> None:
        response = admin.post(
            f"/api/exclusions/{excluded_id(db_session, '<n1@x>')}/allow", json=body
        )

        assert response.status_code == 422

    def test_viewers_cannot_allow(self, viewer: TestClient, db_session: Session) -> None:
        assert self.allow(viewer, db_session, "<n1@x>", "sender").status_code == 403
        assert viewer.get("/api/exclusions").status_code == 403
        assert db_session.scalar(select(FilterEntry)) is None


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/exclusions").status_code == 401
    assert api.post("/api/exclusions/1/restore").status_code == 401


def test_exclusion_kinds_are_listed(admin: TestClient, db_session: Session) -> None:
    prepare(db_session, ad("<n1@x>", 9, "news@promo.example"))

    (item,) = admin.get("/api/exclusions").json()["items"]

    assert item["kind"] == ExclusionKind.MARKETING.value
    assert item["message"]["groups"] == []
