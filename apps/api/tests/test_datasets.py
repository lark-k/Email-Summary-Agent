"""Dataset totals, drills and details must agree under the same visibility rules."""

import pytest
from sqlalchemy import select

from app.models import (
    Annotation,
    ContentRestriction,
    EvalCase,
    EvalResult,
    EvalRun,
    Message,
)
from app.models.enums import UserRole
from tests.api_utils import ADMIN, add_user, seed_threads, sign_in, thread_of
from tests.test_annotation_assignments import ALICE, BOB, LABEL, ROOT, allocate
from tests.test_annotation_confirmations import confirm
from tests.test_annotations_api import annotate, revoke
from tests.test_historical_import import AUTHOR, add_mail, archive, item, load, source
from tests.test_independent_annotations import SECOND, label, login
from tests.test_threads import at
from tests.test_users_api import company

URL = "/api/datasets"


def read(api, path, line="platform", **params):
    response = api.get(f"{URL}/{path}", params={"business_line": line, **params})
    assert response.status_code == 200, response.text
    return response.json()


def summary(api, line="platform"):
    return {row["category"]: row for row in read(api, "summary", line)["categories"]}


def page(api, dataset="train", line="platform", **params):
    return read(api, "threads", line, dataset=dataset, **params)


@pytest.fixture
def history(db_session, api):
    sign_in(api, db_session)
    shared = "A very specific case shared across three conversations."
    ids = [add_mail(db_session, n, shared) for n in range(2, 5)]
    ids.append(add_mail(db_session, 5, "Internal records only", internal=True))
    ids.append(add_mail(db_session, 6, "Independent license question."))
    load(
        db_session,
        archive(
            item(2, False, "demo", held=2),
            item(3, False, "inquiry"),
            item(4, True, "renew"),
            item(5, False, "unclassified", held=3),
            item(6, True, "unclassified"),
        ),
    )
    db_session.commit()
    return ids


def test_fixed_holdout_and_cross_line_negative_drills(api, history):
    platform = summary(api)
    assert platform["demo"]["eval"] == platform["demo"]["eval_with_text"] == 1
    assert platform["demo"]["eval_gap"] == 19
    assert platform["unclassified"]["eval"] == 1
    assert platform["unclassified"]["eval_with_text"] == 0
    assert platform["inquiry"]["isolated"] == 1
    assert platform["inquiry"]["train_gap"] == 5
    assert any(row["train_gap"] is None for row in platform.values())
    assert page(api)["total"] == 0
    assert page(api, "eval", usable=False)["items"][0]["availability"] == "missing"
    assert page(api, "eval", usable=True)["items"][0]["thread_id"] == history[0]
    assert page(api, "isolated")["items"][0]["thread_id"] == history[1]
    license = summary(api, "license")
    negative = license["unclassified"]
    assert negative["eval"] == 3 and negative["eval_with_text"] == 2
    assert negative["train"] == negative["train_with_text"] == negative["train_units"] == 1
    assert negative["train_gap"] == 2
    assert license["renew"]["eval"] == 1
    assert page(api, "isolated", "license")["total"] == 0
    assert page(api, "eval", "license", category="unclassified", usable=True)["total"] == 2
    detail = read(api, f"threads/{history[0]}")
    assert detail["membership"] == "holdout" and detail["author"] == AUTHOR
    assert detail["sources"] == [source(2)] and detail["source"] == "import"
    assert detail["messages"][0]["cleaned_body"].startswith("A very specific")
    assert "body_text" not in detail["messages"][0]
    peer = read(api, f"threads/{history[1]}")
    assert peer["membership"] == "isolated" and peer["group_id"] == detail["group_id"]
    for thread in history[:2]:
        example = read(api, f"threads/{thread}", "license")
        assert example["membership"] == "negative"
        assert example["platform_name"] and example["category"] == "unclassified"
    assert read(api, f"threads/{history[4]}", "license")["fold"] is not None
    assert api.get(f"{URL}/threads/{history[2]}?business_line=platform").status_code == 404


def test_paginated_search_and_retention(api, history, db_session):
    filters = {"q": " rEQUest ", "page_size": 2}
    first = page(api, "eval", "license", **filters)
    second = page(api, "eval", "license", page=2, **filters)
    assert first["total"] == second["total"] == 4
    assert [r["thread_id"] for r in first["items"] + second["items"]] == history[3::-1]
    assert page(api, "eval", q="%")["total"] == 0
    assert page(api, "eval", q=f"#{history[0]}")["total"] == 1
    assert page(api, "eval", q=str(history[2]))["total"] == 0
    for mail in db_session.scalars(select(Message).where(Message.thread_id.in_(history))):
        if mail.thread_id != history[4]:
            mail.cleaned_body = mail.body_text = None
        # Expiry alone must hide any residual text during cleanup.
        mail.bodies_expired_at = at(8, 9)
    db_session.commit()
    expired = read(api, f"threads/{history[4]}", "license")
    assert expired["availability"] == "expired"
    assert expired["messages"][0]["expired"] and not expired["messages"][0]["cleaned_body"]
    assert summary(api, "license")["unclassified"]["train_gap"] == 3
    assert read(api, f"threads/{history[0]}")["availability"] == "available"
    case = db_session.scalar(select(EvalCase).where(EvalCase.thread_id == history[0]))
    case.disabled_at, case.text = at(9, 9), ""
    db_session.commit()
    assert read(api, f"threads/{history[0]}")["availability"] == "disabled"
    assert summary(api)["demo"]["eval_with_text"] == 0
    assert page(api, "eval", usable=False)["total"] == 2


def test_content_rules_and_duplicate_training_units(api, db_session):
    sign_in(api, db_session)
    for n in (2, 3):
        add_mail(db_session, n, "We need a quote for two new seats")
    load(db_session, archive(item(2, False, "quote_new"), item(3, False, "quote_new")))
    db_session.commit()
    for line, code in (("platform", "quote_new"), ("license", "unclassified")):
        stats = summary(api, line)[code]
        assert stats["train"] == stats["train_with_text"] == 2
        assert stats["train_units"] == 1
    first, second = list(db_session.scalars(select(Message).order_by(Message.id)))
    first.from_address = "blocked@example.org"
    db_session.add(ContentRestriction(target="domain", value="example.org"))
    db_session.add(ContentRestriction(target="thread", value=str(second.thread_id)))
    db_session.commit()
    assert summary(api)["quote_new"]["train_gap"] == 5
    assert summary(api, "license")["unclassified"]["train_gap"] == 3
    assert [item["availability"] for item in page(api, usable=False)["items"]] == [
        "restricted",
        "restricted",
    ]


def test_online_evaluation_and_reconfirmation_preserve_the_fixed_boundary(api, history, db_session):
    peer = history[1]
    vote = db_session.scalar(select(Annotation).where(Annotation.thread_id == peer))
    api.post(f"/api/annotations/{vote.id}/unconfirm").raise_for_status()
    assert page(api, "isolated")["total"] == 0
    assert summary(api)["inquiry"]["pending"] == 1
    confirm(api, {"id": vote.id}, "eval")
    assert read(api, f"threads/{peer}")["dataset"] == "isolated"
    assert summary(api)["inquiry"]["eval"] == 0
    assert read(api, f"threads/{peer}", "license")["dataset"] == "eval"
    online = add_mail(db_session, 90, "Please arrange a meeting to present your product.")
    db_session.commit()
    decision = label(api, {"path": f"/api/threads/{online}/annotations"}, False, "demo")
    confirm(api, decision, "eval")
    assert read(api, f"threads/{online}")["membership"] == "eval"
    assert page(api, "eval", category="demo", usable=True)["total"] == 2
    assert page(api, "eval", "license", q=str(online))["total"] == 1


def test_use_is_live_and_only_the_current_decision_counts(api, db_session):
    seed_threads(db_session)
    sign_in(api, db_session)
    add_user(db_session, SECOND, UserRole.ADMIN, name="Other")
    thread = thread_of(db_session, "<i@x>")
    path = f"threads/{thread}"
    data = {"thread": thread, "path": f"/api/threads/{thread}/annotations"}
    assert page(api, "pending")["total"] == 0
    correction = annotate(api, data, "category", "demo")
    assert read(api, path)["source"] == "correction"
    assert page(api, "pending", "license")["total"] == 0
    first = label(api, data, False, "inquiry")
    assert page(api, "pending")["total"] == 1
    assert summary(api)["inquiry"]["pending"] == 1
    confirm(api, first, "train")
    assert page(api)["total"] == summary(api)["inquiry"]["train_units"] == 1
    assert summary(api, "license")["unclassified"]["train"] == 1
    group = read(api, path)["group_id"]
    api.post(f"/api/annotations/{first['id']}/unconfirm").raise_for_status()
    assert page(api)["total"] == 0
    assert read(api, path)["group_id"] == group and read(api, path)["membership"] == "pending"
    confirm(api, first, "train")
    login(api, SECOND)
    other = label(api, data, True, "activation")
    for line in ("platform", "license"):
        assert all(page(api, part, line)["total"] == 0 for part in ("train", "pending"))
    api.post(f"/api/annotations/{other['id']}/adjudicate").raise_for_status()
    assert page(api, "pending")["total"] == 0
    assert page(api, "pending", "license", review_status="labeled")["total"] == 0
    assert page(api, "pending", "license", review_status="reviewed")["total"] == 1
    assert read(api, path, "license")["reviewed_by"] == "Other"
    confirm(api, other, "train")
    assert summary(api, "license")["activation"]["train"] == 1
    revoke(api, other)
    assert summary(api, "license")["activation"]["train"] == 0
    assert read(api, path)["category"] == "inquiry"
    login(api, ADMIN)
    revoke(api, first)
    revoke(api, correction)
    assert page(api, "pending")["total"] == 0


def test_assignments_are_blind_before_submission_and_revoked_on_transfer(api, db_session):
    company(api)
    seed_threads(db_session)
    sign_in(api, db_session)
    alice = add_user(db_session, ALICE, UserRole.ANNOTATOR)
    bob = add_user(db_session, BOB, UserRole.ANNOTATOR)
    thread = thread_of(db_session, "<i@x>")
    work = {"alice": alice.id, "first": thread}
    (a,) = allocate(api, work)
    login(api, ALICE)
    api.post(f"{ROOT}/{a}/label", json=LABEL).raise_for_status()
    assert summary(api)["inquiry"]["pending"] == 1
    detail = read(api, f"threads/{thread}")
    assert detail["reason"] is detail["author"] is None
    assert "SSO question" not in str(detail)
    login(api, ADMIN)
    (b,) = api.post(f"{ROOT}/reassign", json={"assignment_ids": [a], "assignee_id": bob.id}).json()[
        "ids"
    ]
    for email in (ALICE, BOB):
        login(api, email)
        for line in ("platform", "license"):
            assert sum(row["pending"] for row in summary(api, line).values()) == 0
            assert page(api, "pending", line, q=str(thread))["total"] == 0
            assert api.get(f"{URL}/threads/{thread}?business_line={line}").status_code == 404
    api.post(f"{ROOT}/{b}/label", json=LABEL).raise_for_status()
    assert page(api, "pending")["total"] == 1
    login(api, ADMIN)
    allocate(api, work, batch="New pass", assignee_ids=[bob.id])
    login(api, BOB)
    assert page(api, "pending")["total"] == 0
    assert api.get(f"{URL}/threads/{thread}?business_line=platform").status_code == 404


def test_reader_requires_label_access_and_routes_are_read_only(api, db_session):
    for status in (401, 403):
        if status == 403:
            sign_in(api, db_session, UserRole.VIEWER)
        for path in ("summary", "threads&dataset=train", "threads/1"):
            url, _, args = path.partition("&")
            assert api.get(f"{URL}/{url}?business_line=platform&{args}").status_code == status
    assert api.post(f"{URL}/threads/1").status_code == 405


def test_report_filters_never_mix_runs_or_substitute_live_predictions(api, history, db_session):
    run = EvalRun(recall={}, confusion={}, case_count=1)
    db_session.add(run)
    db_session.flush()
    case = db_session.scalar(select(EvalCase).where(EvalCase.thread_id == history[0]))
    db_session.add(
        EvalResult(
            eval_run_id=run.id,
            eval_case_id=case.id,
            expected_category="demo",
            predicted_category="inquiry",
            expected_marketing=False,
            predicted_marketing=False,
            correct=False,
        )
    )
    db_session.commit()
    filters = {"run_id": run.id, "result": "incorrect", "expected": "demo", "predicted": "inquiry"}
    assert page(api, "eval", **filters)["total"] == 1
    assert page(api, "eval", "license", **filters)["total"] == 0
    assert page(api, "eval", **{**filters, "predicted": "demo"})["total"] == 0
    assert page(api, "eval", **{**filters, "run_id": run.id + 1})["total"] == 0
    for suffix in ("dataset=train&run_id=1", "dataset=eval&result=incorrect"):
        assert api.get(f"{URL}/threads?business_line=platform&{suffix}").status_code == 422
