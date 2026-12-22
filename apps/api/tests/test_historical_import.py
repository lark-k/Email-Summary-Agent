"""Synthetic cutover. Never depend on a developer's private archive."""

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.config import Settings
from app.core.errors import AppError
from app.learning.eval_cases import _eval_items
from app.learning.grouping_v1 import digest
from app.learning.history import MANIFESTS, Archive, install
from app.learning.operations import annotation_jsonl
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AnnotationDecision,
    AppUser,
    AuditEvent,
    Classification,
    DatasetGroup,
    EvalCase,
    HistoricalAnnotation,
    HistoricalImport,
    Message,
    Thread,
)
from app.models.enums import MessageSource, SenderKind, UserRole
from tests.api_utils import sign_in
from tests.test_independent_annotations import label
from tests.test_threads import at

TRACKER = "email-group/support-group-tracker.xlsx"
SETTINGS = Settings(_env_file=None)
AUTHOR = "original-user"


def source(n):
    return {"file": TRACKER, "row": n}


def item(n, positive, code, *, held=None):
    return {
        "archive_id": digest(str(n)),
        "is_license": positive,
        "value": code,
        "sources": [source(n)],
        "holdout_row": held,
    }


def archive(*rows):
    return Archive(rows=list(rows), blank=1, files={k: digest(k) for k in (*MANIFESTS, TRACKER)})


def add_mail(db, n, body, *, internal=False):
    thread = Thread(
        subject=f"Request {n}",
        last_customer_message_at=None if internal else at(4, 2),
        last_message_at=at(4, 2),
    )
    thread.messages.append(
        Message(
            dedup_key=f"message-{n}",
            source=MessageSource.FILE,
            internal_date=at(4, 2),
            source_ref=f"archive:{digest(str(n))}:0",
            subject=thread.subject,
            cleaned_body=body,
            body_text=body,
            sender_kind=SenderKind.INTERNAL if internal else SenderKind.CUSTOMER,
        )
    )
    db.add(thread)
    db.flush()
    return thread.id


def load(db, data):
    return install(db, data, {}, annotator=AUTHOR, settings=SETTINGS)


def count(db, table):
    return db.scalar(select(func.count()).select_from(table))


def test_import_freezes_explicit_cases_and_connected_peers_without_changing_classifiers(
    db_session, api
):
    db = db_session
    sign_in(api, db)
    assert api.get("/api/annotations/history-import").json() is None
    shared = "A very specific case shared across three conversations."
    ids = [add_mail(db, n, shared) for n in range(2, 5)]
    ids.append(add_mail(db, 5, "Internal records only", internal=True))
    ids.append(add_mail(db, 6, "Independent license question."))
    rows = [
        item(2, False, "demo", held=2),
        item(3, False, "inquiry"),
        item(4, True, "renew"),
        item(5, False, "unclassified", held=3),
        item(6, True, "unclassified"),
    ]
    rows[0]["sources"].append(source(8))
    data = archive(*rows)
    batch, created = load(db, data)
    assert created
    db.commit()
    author = db.get_one(AppUser, batch.author_id)
    assert (author.name, author.enabled, author.role) == (AUTHOR, False, UserRole.VIEWER)
    assert count(db, Classification) == 0
    assert count(db, Annotation) == count(db, AnnotationDecision) == 5
    assert count(db, HistoricalAnnotation) == count(db, AnnotationConfirmation) == 5
    assert batch.summary["groups"] == 3
    assert db.get_one(HistoricalAnnotation, digest("2")).sources == [source(2), source(8)]
    group_ids = {db.get_one(HistoricalAnnotation, digest(str(i))).group_id for i in (2, 3, 4)}
    assert len(group_ids) == 1
    assert db.get_one(DatasetGroup, group_ids.pop()).purpose == "eval"
    cases = {row.thread_id: row for row in db.scalars(select(EvalCase))}
    assert set(cases) == set(ids[:4])
    assert cases[ids[0]].text == shared and cases[ids[0]].category == "demo"
    assert cases[ids[1]].business_line == "license" and cases[ids[1]].category is None
    assert cases[ids[2]].license_label == "renew"
    assert cases[ids[3]].text == "" and not cases[ids[3]].post_starts
    assert [case.thread_id for case, _ in _eval_items(db, None)] == [ids[0]]
    exported = json.loads(annotation_jsonl(db))
    assert exported["thread_id"] == ids[-1]
    report = api.get("/api/annotations/history-import").json()
    assert report["digest"] == batch.digest
    assert shared not in json.dumps(report)
    summary = report["summary"]
    assert summary["duplicates"] == 1 and summary["source_rows"] == 7
    assert summary["platform"]["inquiry"]["isolated"] == 1
    assert summary["platform"]["unclassified"]["eval_with_text"] == 0
    assert summary["platform"]["demo"]["eval_gap"] == 19
    assert summary["license"]["unclassified"]["eval"] == 3
    assert summary["license"]["unclassified"]["train"] == 1
    assert summary["license"]["unclassified"]["train_gap"] == 2
    assert summary["platform"]["inquiry"]["train_gap"] == 5
    assert summary["platform"]["tech_support_reset"]["train_gap"] is None
    response = api.get("/api/annotations/threads?status=labeled").json()
    assert {row["id"] for row in response["items"]} == set(ids)
    assert api.get(f"/api/threads/{ids[3]}").status_code == 200
    path = f"/api/threads/{ids[0]}/annotations"
    info = api.get(path + "?view=labels").json()["items"][0]
    assert info["created_by_name"] == AUTHOR and info["is_final"]
    assert info["platform_label"] == "demo" and not info["is_license"]
    # A later disagreement stays disputed. Replaying the source cannot reactivate the old vote.
    assert label(api, {"path": path}, True, "trial")["review_status"] == "disputed"
    replay, created = load(db, data)
    assert not created and replay.digest == batch.digest
    db.expire_all()
    assert count(db, Annotation) == 6
    assert count(db, HistoricalImport) == 1
    assert (
        db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == "historical_annotations_imported")
        )
        == 1
    )
    assert not db.get_one(AnnotationConfirmation, cases[ids[0]].confirmation_id).active
    assert api.get(path + "?view=labels").json()["items"][0]["review_status"] == "disputed"
    with pytest.raises(AppError) as exc:
        load(db, archive(*rows[:-1]))
    assert exc.value.details[0]["code"] == "archive_already_closed"


def test_no_replay_after_deletion_and_report_is_admin_only(db_session, api):
    db = db_session
    sign_in(api, db, role=UserRole.VIEWER)
    assert api.get("/api/annotations/history-import").status_code == 403
    add_mail(db, 2, "Hello")
    data = archive(item(2, False, "demo", held=2))
    load(db, data)
    db.delete(db.scalar(select(Annotation)))
    db.flush()
    db.expire_all()
    row = db.get_one(HistoricalAnnotation, digest("2"))
    assert row.annotation_id is row.confirmation_id is None
    assert not load(db, data)[1] and count(db, Annotation) == 0


def test_no_partial_import_if_bound_to_an_existing_training_group(db_session, api):
    from tests.test_annotation_confirmations import confirm

    db = db_session
    sign_in(api, db)
    thread_id = add_mail(db, 2, "Same exact text")
    add_mail(db, 3, "Same exact text")
    vote = label(api, {"path": f"/api/threads/{thread_id}/annotations"}, False, "demo")
    assert confirm(api, vote, "train")["purpose"] == "train"
    with pytest.raises(AppError) as exc, db.begin_nested():
        load(db, archive(item(3, False, "demo", held=2)))
    assert exc.value.details[0]["code"] == "cross_purpose_duplicate"
    assert count(db, HistoricalImport) == 0 and count(db, Annotation) == 1
    assert count(db, AppUser) == 1
    with pytest.raises(AppError) as exc:
        load(db, archive(item(2, True, "renew")))
    assert exc.value.details[0]["code"] == "archive_existing_label"


def test_import_rechecks_a_loaded_thread_after_a_message_moves(db_session):
    db = db_session
    tid = add_mail(db, 2, "A question")
    other = add_mail(db, 3, "A second question")
    # Keep the loaded collection alive. Updating the FK alone leaves it stale.
    cached = db.get_one(Thread, tid)
    assert len(cached.messages) == 1
    db.scalar(select(Message).where(Message.thread_id == other)).thread_id = tid
    db.flush()
    assert db.scalar(select(func.count()).select_from(Message).where(Message.thread_id == tid)) == 2
    with pytest.raises(AppError) as exc:
        load(db, archive(item(2, True, "activation")))
    assert exc.value.details[0]["code"] == "archive_merged_threads"
    assert len(cached.messages) == 2
    assert count(db, Annotation) == count(db, HistoricalImport) == 0


@pytest.mark.parametrize("problem", ["missing", "restricted", "expired"])
def test_unavailable_or_ambiguous_mail_stops_cutover(db_session, problem):
    from app.models import ContentRestriction

    db = db_session
    tid = add_mail(db, 2, "A question")
    if problem == "restricted":
        db.add(ContentRestriction(target="thread", value=str(tid)))
    if problem == "expired":
        db.scalar(select(Message)).bodies_expired_at = at(5, 2)
    db.flush()
    with pytest.raises(AppError):
        load(db, archive(item(3 if problem == "missing" else 2, True, "activation")))
    assert count(db, Annotation) == 0


def test_reject_duplicate_or_misplaced_sources():
    row = item(2, True, "renew")
    for other in (
        row,
        item(3, True, "renew", held=2),
        item(3, False, "renew"),
        item(3, False, "demo") | {"sources": [source(2)]},
        item(3, True, "trial") | {"sources": [{"file": "/mail.txt", "row": 3}]},
    ):
        with pytest.raises(ValidationError):
            archive(row, other)


def test_historical_inputs_keep_the_first_request_even_after_empty_replies():
    from app.learning.eval_cases import customer_parts

    def post(text):
        return Message(sender_kind=SenderKind.CUSTOMER, cleaned_body=text)

    messages = [post(text) for text in ("opening", "two", "three", "four", "", " ", "")]
    settings = Settings(_env_file=None, example_max_messages=3)
    assert customer_parts(messages, settings, keep_opening=True) == ["opening", "three", "four"]
    settings.example_max_messages = 1
    assert customer_parts(messages, settings, keep_opening=True) == ["opening"]
    assert not customer_parts([post(None)], settings, keep_opening=True)


def test_fixed_platform_cohort_reserves_usable_license_groups():
    from app.learning.partitions import Assignment, Strata, stratify

    labels = {
        f"case-{i:02}": Strata({"trial"}, set(), {"trial"} if i < 23 else set()) for i in range(100)
    }
    labels.update(
        {
            f"platform-{i:02}": Strata({"unclassified"}, {"demo"}, {"unclassified"})
            for i in range(110)
        }
    )
    # A protected minority class already fills the negative License quota.
    fixed = {f"platform-{i:02}": Assignment("eval", 0) for i in range(22)}
    for key in fixed:
        labels[key].platform = {"inquiry"}
    plan = stratify(labels, fixed, fixed_platform=True)
    assert all(plan[f"platform-{i:02}"].purpose == "train" for i in range(22, 110))
    remaining = [plan[f"case-{i:02}"] for i in range(23) if plan[f"case-{i:02}"].purpose == "train"]
    assert len(remaining) == 3
    assert len({side.fold for side in remaining}) == 3
    assert sum(side.purpose == "eval" for side in plan.values()) == 42


def test_invalid_cli_delivery_never_prints_raw_input(monkeypatch, capsys):
    import io
    import sys

    from app.cli import EXIT_ERROR, main

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"secret_message":"private"}')))
    status = main(
        ["import-annotations", "--annotator", AUTHOR, "--apply"],
        session_factory=lambda: pytest.fail("invalid input must fail before writing"),
        settings=SETTINGS,
    )
    assert status == EXIT_ERROR
    assert "private" not in capsys.readouterr().err
