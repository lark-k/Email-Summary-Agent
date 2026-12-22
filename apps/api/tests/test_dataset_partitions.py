"""Shared, permanent partitions across both business lines."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.grouping_v1 import (
    body_fingerprint,
    clusters,
    duplicate_reason,
    lookup_keys,
    template_signature,
)
from app.learning.partitions import Assignment, Strata, stratify
from app.learning.retention import apply_retention
from app.models import (
    Annotation,
    AnnotationConfirmation,
    AuditEvent,
    DatasetFingerprint,
    DatasetGroup,
    EvalCase,
    Example,
    Message,
    Thread,
)
from tests.api_utils import sign_in
from tests.db_utils import alembic_config
from tests.test_annotation_confirmations import BODY, confirm, history, new_annotation
from tests.test_classify import prepare
from tests.test_independent_annotations import label
from tests.test_threads import at, msg


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api


def sheet(
    api: TestClient,
    db: Session,
    key: str,
    body: str,
    code: str = "reset",
    *,
    positive: bool = True,
    subject: str = "Reset license",
) -> dict:
    (thread_id,) = prepare(db, msg(f"<{key}@x>", at(2, 9), body_text=body, subject=subject))
    return label(api, {"path": f"/api/threads/{thread_id}/annotations"}, positive, code)


def test_short_templates_require_domain_topic_and_body() -> None:
    token = template_signature("a@client.org", "License reset 123", "Please reset ABC123 now.")
    assert token
    assert token == template_signature(
        "b@CLIENT.ORG", "Re: Fwd: License reset 456", "Please reset DEF456 now."
    )
    assert token != template_signature(
        "b@other.org", "License reset 456", "Please reset DEF456 now."
    )
    assert token != template_signature("b@client.org", "Renewal", "Please reset DEF456 now.")
    assert token != template_signature(
        "b@client.org", "License reset 456", "Please renew DEF456 now."
    )
    assert template_signature("client.org", "Reset", "Please reset ABC123 now.") is None
    assert template_signature("a@client.org", "Reset", "ABC123") is None


def test_transitive_clustering_and_near_match_index() -> None:
    def signature(key: str, body: str) -> dict:
        return {
            "gmail_threads": [],
            "message_keys": [],
            "message_ids": [key],
            "bodies": [body_fingerprint(body)],
        }

    one = signature("a", BODY)
    two = signature("b", BODY.replace("twelve", "eleven"))
    three = signature("b", "A separate invoicing question.")
    four = signature("c", "A new customer inquiry.")
    assert duplicate_reason(one, two) == "near_duplicate"
    assert set(lookup_keys(one)) & set(lookup_keys(two))
    assert duplicate_reason(one, three) is None
    samples = {i: (i, item) for i, item in enumerate([one, two, three, four])}
    assert clusters(samples) == clusters(dict(reversed(samples.items()))) == [[0, 1, 2], [3]]


def test_stratification_keeps_license_coverage_then_balances_platform() -> None:
    labels = {f"r{i}": Strata({"reset"}) for i in range(23)}
    labels.update(
        {f"n{i}": Strata({"unclassified"}, {"demo" if i % 2 else "inquiry"}) for i in range(100)}
    )
    fixed = {"r0": Assignment("train", 1), "n99": Assignment("eval", 3)}
    plan = stratify(labels, fixed)
    assert plan == stratify(dict(reversed(labels.items())), fixed)
    assert fixed.items() <= plan.items()
    assert sum(v.purpose == "eval" for k, v in plan.items() if k.startswith("r")) == 20
    assert len({v.fold for k, v in plan.items() if k.startswith("r") and v.purpose == "train"}) == 3
    for category in ["demo", "inquiry"]:
        assert (
            sum(v.purpose == "eval" for k, v in plan.items() if category in labels[k].platform)
            == 10
        )
    labels["extra"] = Strata({"reset"})
    assert plan.items() <= stratify(labels, plan).items()


def test_scarce_platform_groups_are_reserved_when_license_has_alternatives() -> None:
    labels = {f"normal-{i}": Strata({"unclassified"}, {"inquiry"}) for i in range(25)}
    labels.update({f"rare-{i}": Strata({"unclassified"}, {"demo"}) for i in range(5)})
    plan = stratify(labels, {})
    assert all(plan[f"rare-{i}"].purpose == "train" for i in range(5))
    assert sum(row.purpose == "eval" for row in plan.values()) == 20


def test_batch_keeps_independent_labels_and_one_training_group(
    admin: TestClient, db_session: Session
) -> None:
    first = sheet(admin, db_session, "one", "Please reset ABC123 now.")
    second = sheet(
        admin,
        db_session,
        "two",
        "Please reset DEF456 now.",
        "demo",
        positive=False,
        subject="Re: Reset license",
    )
    ids = [second["id"], first["id"]]
    result = admin.post("/api/annotations/confirm-batch", json={"annotation_ids": ids})
    assert result.is_success, result.text
    rows = result.json()
    assert [r["annotation_id"] for r in rows] == ids
    assert rows[0]["group_id"] == rows[1]["group_id"]
    assert {r["purpose"] for r in rows} == {"train"}
    exported = [json.loads(line) for line in admin.get("/api/annotations/export").text.splitlines()]
    group = db_session.get_one(DatasetGroup, rows[0]["group_id"])
    assert {(r["group"], r["fold"]) for r in exported} == {(group.id, group.fold)}
    assert [(r["license_label"], r["platform_label"]) for r in exported] == [
        ("reset", None),
        ("unclassified", "demo"),
    ]
    assert db_session.scalar(select(Example.id)) is None
    more = sheet(admin, db_session, "three", "Please reset GHI789 now.", "renew")
    denied = admin.post(f"/api/annotations/{more['id']}/confirm", json={"purpose": "eval"})
    assert denied.status_code == 409
    assert denied.json()["error"]["details"][0]["match"] == "same_template"
    assert confirm(admin, more)["group_id"] == group.id


def test_incremental_confirmations_count_groups_and_keep_folds(
    admin: TestClient, db_session: Session
) -> None:
    items = [
        sheet(admin, db_session, word, f"Please reset my {word} key.")
        for word in ("red", "green", "blue", "orange")
    ]
    results = [confirm(admin, item) for item in items]
    assert [r["purpose"] for r in results] == ["train"] * 3 + ["eval"]
    assert len({db_session.get_one(DatasetGroup, r["group_id"]).fold for r in results[:3]}) == 3
    assert [confirm(admin, item)["id"] for item in items] == [r["id"] for r in results]


@pytest.mark.parametrize(
    ("positive", "value"), [(True, "renew"), (True, "unclassified"), (False, "demo")]
)
def test_frozen_case_preserves_actual_business_labels(
    admin: TestClient, db_session: Session, positive: bool, value: str
) -> None:
    item = sheet(admin, db_session, "annotated", BODY, value, positive=positive)
    row = confirm(admin, item, "eval")
    case = db_session.scalars(select(EvalCase)).one()
    assert case.confirmation_id == row["id"]
    assert case.business_line == ("license" if positive else "platform")
    assert case.category == item["platform_label"]
    assert case.license_label == item["license_label"]
    assert case.subtype == item["subtype"]
    assert not admin.get("/api/annotations/export").text
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(text("UPDATE eval_case SET business_line='platform'"))
    assert admin.post(f"/api/annotations/{item['id']}/unconfirm").is_success
    assert admin.get("/api/annotations/pending").json()["items"][0]["thread_purpose"] == "eval"
    changed = label(admin, {"path": f"/api/threads/{item['thread_id']}/annotations"}, True, "trial")
    assert (
        admin.post(
            f"/api/annotations/{changed['id']}/confirm", json={"purpose": "train"}
        ).status_code
        == 409
    )
    assert changed["thread_purpose"] == "eval" and changed["purpose"] is None
    assert confirm(admin, changed)["group_id"] == row["group_id"]
    audit = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "annotation_confirmation_withdrawn")
    ).one()
    assert audit.before == {"group_id": row["group_id"], "purpose": "eval"}
    assert not admin.get("/api/annotations/export").text


@pytest.mark.parametrize(
    ("key", "body", "reason"),
    [
        ("expired", "Entirely new text under the same identity.", "message_id"),
        ("copy", BODY.replace("twelve", "eleven"), "near_duplicate"),
    ],
)
def test_blacklist_outlives_expiry_and_all_source_rows(
    admin: TestClient, db_session: Session, key: str, body: str, reason: str
) -> None:
    original = sheet(admin, db_session, "expired", BODY)
    decision = confirm(admin, original, "eval")
    assert admin.post(f"/api/annotations/{original['id']}/unconfirm").is_success
    counts = apply_retention(
        db_session, Settings(_env_file=None), now=datetime.now(UTC) + timedelta(days=4000)
    )
    assert counts["eval_cases"] == 1
    case = db_session.scalars(select(EvalCase)).one()
    assert case.disabled_at and not case.text and not case.subject
    db_session.execute(delete(Message).where(Message.thread_id == original["thread_id"]))
    db_session.execute(delete(Thread).where(Thread.id == original["thread_id"]))
    db_session.flush()
    assert db_session.scalar(select(AnnotationConfirmation.id)) is None
    permanent = db_session.scalars(
        select(DatasetFingerprint).where(DatasetFingerprint.group_id == decision["group_id"])
    ).one()
    for raw in [BODY, "<expired@x>", "customer.example", "Reset license"]:
        assert raw not in str(permanent.fingerprints)
    copy = new_annotation(admin, db_session, key, body)
    rejected = admin.post(f"/api/annotations/{copy['id']}/confirm", json={"purpose": "train"})
    assert rejected.status_code == 409, rejected.text
    detail = rejected.json()["error"]["details"][0]
    assert detail["match"] == reason and detail["annotation_id"] is None
    assert not history(admin, copy)
    assert confirm(admin, copy)["group_id"] == decision["group_id"]


def test_sql_cannot_reassign_or_erase_the_partition(admin: TestClient, db_session: Session) -> None:
    item = sheet(admin, db_session, "fixed", BODY)
    held = confirm(admin, item, "eval")
    db_session.expire_all()
    for statement in [
        "UPDATE annotation SET purpose='train' WHERE id=:aid",
        "UPDATE annotation_confirmation SET purpose='train' WHERE id=:cid",
        "UPDATE dataset_group SET purpose='train' WHERE id=:gid",
        "DELETE FROM dataset_fingerprint WHERE group_id=:gid",
        "UPDATE annotation_confirmation SET fingerprints='{}' WHERE id=:cid",
    ]:
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(
                text(statement), {"aid": item["id"], "cid": held["id"], "gid": held["group_id"]}
            )
    assert admin.post(f"/api/annotations/{item['id']}/unconfirm").is_success
    original = db_session.get_one(AnnotationConfirmation, held["id"])
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            AnnotationConfirmation(
                annotation_id=item["id"],
                confirmed_by_id=held["confirmed_by_id"],
                purpose="train",
                category=original.category,
                group_id=original.group_id,
                split_key=original.split_key,
                fingerprints=original.fingerprints,
            )
        )
        db_session.flush()
    assert confirm(admin, item)["purpose"] == "eval"


def test_upgrade_remembers_historical_evaluation_before_switch_to_training(
    admin: TestClient, db_session: Session
) -> None:
    item = new_annotation(admin, db_session)
    old = confirm(admin, item, "eval")
    assert admin.post(f"/api/annotations/{item['id']}/unconfirm").is_success
    conn = db_session.connection()
    cfg = alembic_config(conn)
    command.downgrade(cfg, "caf32346640e")
    try:
        # Reproduce the old purpose-switch workflow, including a v1 fingerprint.
        conn.execute(
            text("UPDATE annotation_confirmation SET fingerprints=fingerprints-'templates'")
        )
        conn.execute(
            text("""
            INSERT INTO annotation_confirmation
                (annotation_id, purpose, category, split_key, fingerprints,
                 confirmed_by_id, supersedes_id)
            SELECT annotation_id, 'example', category, split_key, fingerprints, confirmed_by_id, id
            FROM annotation_confirmation WHERE id=:cid"""),
            {"cid": old["id"]},
        )
        conn.execute(
            text("""UPDATE annotation SET purpose='example',
            confirmation_status='confirmed' WHERE id=:aid"""),
            {"aid": item["id"]},
        )
    finally:
        command.upgrade(cfg, "head")
        db_session.expire_all()
    recent, original = history(admin, item)
    assert recent["purpose"] == "train" and not recent["active"]
    assert recent["invalidated_reason"] == "historical_eval_overlap"
    assert original["purpose"] == "eval" and original["group_id"]
    assert db_session.get_one(Annotation, item["id"]).confirmation_status == "pending"
    assert not admin.get("/api/annotations/export").text
    assert confirm(admin, item)["group_id"] == original["group_id"]
