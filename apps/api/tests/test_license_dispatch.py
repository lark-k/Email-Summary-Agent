"""Exercise queue safety and receipt reconciliation without a live License Server."""

import json
from datetime import timedelta

import httpx2
import pytest
from sqlalchemy import select

from app.admin.threads import thread_detail
from app.core.config import Settings
from app.learning.configs import ensure_active, save_snapshot
from app.models import ConfigState, ContentRestriction, LicenseTask, MailGroup, Message, Thread
from app.models.enums import MessageSource
from app.pipeline.dispatch import LAB_URL, deliver, dispatch, enabled, payload
from app.pipeline.license import record_decision
from app.pipeline.workflow_config import License, Platform, Workflows
from tests.test_classify import prepare, quote
from tests.test_threads import at, internal, reply


@pytest.fixture
def config(db_session):
    db_session.add(MailGroup(address="sales@example.com", name="Sales"))
    db_session.flush()
    return ensure_active(db_session, Settings(_env_file=None, classification_url="http://local"))


def enqueue(session, config, message, intent="trial"):
    (tid,) = prepare(session, message)
    thread = session.get_one(Thread, tid)
    session.expire(thread, ["messages"])
    latest = max(thread.messages, key=lambda m: m.internal_date)
    row = record_decision(session, thread, latest.id, config.id, {"code": intent, "reasons": []})
    session.flush()
    return session.get_one(LicenseTask, row.details["task_id"])


class Relay:
    def __init__(self):
        self.posts = []
        self.reads = []
        self.overrides = {}
        self.status = 200

    def __call__(self, request):
        if request.method == "POST":
            self.posts.append(json.loads(request.content))
            assert request.url.path == "/v1/requests"
        else:
            self.reads.append(request.url.path)
        body = self.posts[-1]
        return httpx2.Response(
            self.status,
            json={
                "request_id": body["request_id"],
                "ticket": "LA-" + body["request_id"][:12].upper(),
                "conversation": body["conversation"],
                "intent": body["intent"],
                "state": "staged",
                "matched": "customer",
                "proposal_id": "ABCD23",
                "test": body["source"] == "fixture",
                "action": "create_trial",
                "customer_name": "must not be stored",
                **self.overrides,
            },
        )

    def send(self, session, task, now=None):
        with httpx2.Client(transport=httpx2.MockTransport(self), base_url=LAB_URL) as client:
            result = deliver(session, client, task.id, task.thread_id, now or at(3, 9))
            session.flush()
            return result


def test_agent_requires_explicit_local_opt_in():
    assert dispatch(None, Settings(_env_file=None)) == {}
    settings = Settings(_env_file=None, license_agent_url=LAB_URL, license_agent_token="local")
    assert enabled(settings)
    for field, value in [
        ("license_agent_url", "http://other:8091"),
        ("license_agent_token", None),
        ("mail_source", "gmail"),
        ("email_sender", "gmail"),
        ("auth_mode", "google"),
    ]:
        assert not enabled(settings.model_copy(update={field: value}))


def test_retry_reads_same_ticket_and_exposes_minimal_result(db_session, config):
    agent = Relay()
    task = enqueue(db_session, config, quote())
    agent.status = 503
    assert agent.send(db_session, task) == "retry"
    assert task.status == "pending" and task.attempts == 1
    assert thread_detail(db_session, task.thread_id).license.retrying
    assert task.retry_at == at(3, 9) + timedelta(seconds=10)
    assert agent.send(db_session, task) == "skipped"
    agent.status = 200
    assert agent.send(db_session, task, task.retry_at) == "delivered"
    assert agent.posts[0] == agent.posts[1]
    assert "customer_name" not in task.agent_result
    ticket = task.agent_result["ticket"]
    assert not task.attempts
    assert agent.send(db_session, task) == "skipped"
    agent.overrides["state"] = "executed"
    assert agent.send(db_session, task, task.retry_at) == "refreshed"
    assert agent.reads == ["/v1/requests/" + task.agent_result["request_id"]]
    assert agent.send(db_session, task, at(4, 10)) == "skipped"
    assert task.retry_at is None
    info = thread_detail(db_session, task.thread_id).license
    assert info.status == "dispatched" and not info.retrying
    assert info.agent.model_dump() == {"ticket": ticket, "state": "executed"}


@pytest.mark.parametrize("status", [400, 409, 413, 415, 422])
def test_permanent_rejection_requires_review_instead_of_reposting(db_session, config, status):
    agent = Relay()
    agent.status = status
    task = enqueue(db_session, config, quote())
    assert agent.send(db_session, task) == "held"
    assert agent.send(db_session, task, at(4, 10)) == "skipped"
    assert len(agent.posts) == 1 and task.retry_at is None
    thread = db_session.get_one(Thread, task.thread_id)
    row = thread.license_decision
    assert row.status == "review" and row.details["reasons"] == ["dispatch_blocked"]
    rejected = record_decision(
        db_session,
        thread,
        row.message_id,
        config.id,
        {**row.details, "code": "unclassified", "reasons": [], "reviewed": True},
    )
    assert rejected.status == "not_dispatched"
    assert {"task_id", "agent", "retrying"}.isdisjoint(rejected.details)


def test_changing_product_after_qualifying_reply_starts_separate_request(db_session, config):
    first = enqueue(db_session, config, quote(body_text="Product: Desktop"))
    detail = reply("<detail@x>", at(2, 11), "<q@x>", body_text="Seats: 8")
    assert enqueue(db_session, config, detail) is first
    other = reply("<other@x>", at(2, 12), "<q@x>", body_text="Product: Enterprise\nSeats: 2")
    second = enqueue(db_session, config, other)
    assert first.id != second.id
    thread = db_session.get_one(Thread, second.thread_id)
    assert payload(thread, second)["posts"] == ["Product: Enterprise\nSeats: 2"]
    back = reply("<back@x>", at(2, 13), "<q@x>", body_text="Product: Desktop")
    assert enqueue(db_session, config, back) is first
    assert payload(thread, first)["posts"] == ["Product: Desktop", "Seats: 8", "Product: Desktop"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"ticket": "LA-000000000000"},
        {"request_id": "a" * 64},
        {"conversation": -1},
        {"state": "unknown"},
        {"intent": "renew"},
        {"test": True},
    ],
)
def test_unrelated_or_malformed_receipt_never_acknowledges(db_session, config, overrides):
    task = enqueue(db_session, config, quote())
    agent = Relay()
    agent.overrides = overrides
    assert agent.send(db_session, task) == "retry"
    assert task.status == "pending" and task.agent_result is None


@pytest.mark.parametrize(
    "block", ["retained", "restricted", "gmail", "changed", "newer", "conflict"]
)
def test_revalidates_at_delivery(db_session, config, block):
    task = enqueue(db_session, config, quote())
    message = db_session.get_one(Message, task.message_id)
    if block == "retained":
        message.bodies_expired_at = at(3, 1)
    elif block == "restricted":
        db_session.add(ContentRestriction(target="thread", value=str(task.thread_id)))
    elif block == "gmail":
        message.source = MessageSource.GMAIL
    elif block == "changed":
        new = Workflows(license=License(review=("trial",)))
        alternate = save_snapshot(
            db_session, {**config.snapshot, "workflows": new.model_dump(mode="json")}
        )
        db_session.get_one(ConfigState, 1).active_id = alternate.id
    elif block == "newer":
        prepare(db_session, reply("<later@x>", at(2, 12), "<q@x>", body_text="Withdrawn"))
        db_session.expire(message.thread, ["messages"])
    else:
        message.thread.assignment_conflict = True
    db_session.flush()
    agent = Relay()
    assert agent.send(db_session, task) == "held"
    assert not agent.posts and message.thread.license_decision.status == "review"


def test_clarification_uses_original_ticket_and_excludes_staff(db_session, config):
    agent = Relay()
    agent.overrides = {"state": "review", "proposal_id": None, "action": None}
    task = enqueue(db_session, config, quote(body_text="Please send a trial for 3 seats."))
    assert agent.send(db_session, task) == "delivered"
    before = task.agent_result["ticket"]
    prepare(db_session, internal("<staff@x>", at(2, 11), "<q@x>", body_text="Private note"))
    second = reply("<second@x>", at(2, 12), "<q@x>", body_text="Product: Lab Desktop")
    assert enqueue(db_session, config, second) is task
    agent.overrides = {}
    assert agent.send(db_session, task) == "delivered"
    assert task.agent_result["ticket"] == before
    assert agent.posts[-1]["posts"] == ["Please send a trial for 3 seats.", "Product: Lab Desktop"]
    assert agent.posts[-1]["source"] == "archive"
    third = reply("<third@x>", at(2, 13), "<q@x>", body_text="Any update?")
    assert enqueue(db_session, config, third) is task
    assert agent.send(db_session, task) == "skipped"
    assert thread_detail(db_session, task.thread_id).license.agent.ticket == before
    assert len(agent.posts) == 2


def test_distinct_requests_and_old_poll_do_not_overwrite_new_decision(db_session, config):
    agent = Relay()
    first = enqueue(db_session, config, quote(body_text="Case ID: 12\nProduct: Desktop"))
    assert agent.send(db_session, first) == "delivered"
    second = enqueue(
        db_session,
        config,
        reply("<next@x>", at(2, 12), "<q@x>", body_text="Case ID: 24\nProduct: Enterprise"),
    )
    assert second.id != first.id
    assert (
        enqueue(db_session, config, reply("<seats@x>", at(2, 13), "<q@x>", body_text="Seats: 3"))
        is second
    )
    thread = db_session.get_one(Thread, second.thread_id)
    assert payload(thread, second)["posts"] == ["Case ID: 24\nProduct: Enterprise", "Seats: 3"]
    assert agent.send(db_session, first, first.retry_at) == "refreshed"
    assert thread.license_decision.status == "pending"
    assert not thread.license_decision.details.get("agent")
    new = Workflows(platform=Platform(review=("demo",)))
    changed = save_snapshot(
        db_session, {**config.snapshot, "workflows": new.model_dump(mode="json")}
    )
    db_session.get_one(ConfigState, 1).active_id = changed.id
    db_session.flush()
    assert agent.send(db_session, second) == "delivered"
    assert first.agent_result["ticket"] != second.agent_result["ticket"]
    assert len(list(db_session.scalars(select(LicenseTask)))) == 2
