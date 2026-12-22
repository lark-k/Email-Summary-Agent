from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.errors import AppError
from app.learning.annotations import AnnotationRequest, create_annotation
from app.learning.confirmations import confirm_annotation
from app.learning.isolation import (
    body_fingerprint,
    default_purpose,
    digest,
    duplicate_reason,
    input_fingerprints,
)
from app.models import Annotation, AnnotationConfirmation, AppUser, MailGroup, Message, Thread
from app.models.enums import SenderKind, UserRole
from app.pipeline.cleaning import clean_messages, load_cleaning_rules
from app.pipeline.filters import FilterRules, apply_filters
from tests.api_utils import sign_in
from tests.db_utils import alembic_config
from tests.test_annotations_api import annotate, detail, revoke
from tests.test_classify import prepare
from tests.test_models import make_message
from tests.test_threads import COMPANY_DOMAINS, at, msg, reply

BODY = (
    "Please arrange an enterprise demonstration of single sign-on and team management. "
    "We have twelve departments and need a detailed security review before purchase."
)


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def new_annotation(
    api: TestClient,
    session: Session,
    key: str = "one",
    body: str = BODY,
    field: str = "category",
    value: Any = "demo",
) -> dict:
    ids = prepare(session, msg(f"<{key}@x>", at(2, 9), body_text=body))
    return annotate(api, {"thread": ids[0]}, field, value)


def confirm(api: TestClient, annotation: dict, purpose: str | None = None) -> dict:
    response = api.post(
        f"/api/annotations/{annotation['id']}/confirm", json={"purpose": purpose} if purpose else {}
    )
    assert response.status_code == 200, response.text
    return response.json()


def history(api: TestClient, annotation: dict) -> list[dict]:
    response = api.get(f"/api/annotations/{annotation['id']}/confirmations")
    assert response.status_code == 200, response.text
    return response.json()["items"]


@pytest.mark.parametrize("category", ["demo", "quote_new", "unclassified"])
def test_hash_split_is_stable_and_stratified(category: str) -> None:
    keys = [digest(f"input-{i}") for i in range(2000)]
    assignments = {key: default_purpose(category, key) for key in keys}
    assert assignments == {key: default_purpose(category, key) for key in reversed(keys)}
    fraction = sum(value == "train" for value in assignments.values()) / len(keys)
    assert 0.75 < fraction < 0.85
    assert any(default_purpose(category, key) != default_purpose("inquiry", key) for key in keys)


def test_confirm_records_default_assignment_and_is_idempotent(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    result = confirm(admin, annotation)
    db_session.expire_all()
    row = db_session.get_one(AnnotationConfirmation, result["id"])
    # The first independent group of a class is reserved for training.
    assert result["purpose"] == "train" and row.group_id is not None
    assert result["active"] is True
    assert result["confirmed_by_id"] == annotation["created_by_id"]
    assert result["category"] == "demo"
    assert row.fingerprints["message_ids"] == ["<one@x>"]
    assert BODY not in str(row.fingerprints)
    assert confirm(admin, annotation)["id"] == result["id"]
    assert len(history(admin, annotation)) == 1
    current = db_session.get_one(Annotation, annotation["id"])
    db_session.refresh(current)
    assert (current.confirmation_status, current.purpose) == ("confirmed", result["purpose"])


def test_confirm_without_body_and_before_classification(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(
        admin, db_session, field="summary_en", value="A demonstration request"
    )
    response = admin.post(f"/api/annotations/{annotation['id']}/confirm")
    assert response.status_code == 200, response.text
    assert response.json()["category"] == "unclassified"


@pytest.mark.parametrize(
    ("second_body", "match"),
    [
        (BODY.upper().replace(" ", "  "), "body_fingerprint"),
        (BODY.replace("twelve", "eleven"), "near_duplicate"),
    ],
)
def test_cross_side_copies_are_rejected_and_same_side_allowed(
    admin: TestClient, db_session: Session, second_body: str, match: str
) -> None:
    first = new_annotation(admin, db_session)
    second = new_annotation(admin, db_session, "two", second_body)
    confirm(admin, first, "train")
    response = admin.post(f"/api/annotations/{second['id']}/confirm", json={"purpose": "eval"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"][0]["match"] == match
    assert history(admin, second) == []
    assert confirm(admin, second, "train")["active"] is True


@pytest.mark.parametrize(
    ("identity", "match"),
    [
        ("rfc_message_id", "message_id"),
        ("gmail_thread_id", "gmail_thread_id"),
    ],
)
def test_identity_matches_block_even_with_different_body_and_category(
    admin: TestClient, db_session: Session, identity: str, match: str
) -> None:
    first = new_annotation(admin, db_session)
    second = new_annotation(
        admin, db_session, "two", "A completely different refund request", value="inquiry"
    )
    messages = list(db_session.scalars(select(Message).order_by(Message.id)))
    for message in messages:
        setattr(message, identity, "<shared@x>" if identity == "rfc_message_id" else "gmail-shared")
    db_session.flush()
    confirm(admin, first, "train")
    response = admin.post(f"/api/annotations/{second['id']}/confirm", json={"purpose": "eval"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"][0]["match"] == match


def test_two_unrelated_inputs_may_use_opposite_sides(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    second = new_annotation(
        admin, db_session, "two", "Reset my password, the recovery link has expired."
    )
    assert confirm(admin, first, "train")["active"]
    assert confirm(admin, second, "eval")["active"]


def test_thread_fields_inherit_one_immutable_assignment(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    second = annotate(admin, {"thread": first["thread_id"]}, "summary_en", "Manual summary")
    one = confirm(admin, first, "train")
    two = confirm(admin, second)
    assert two["purpose"] == "train"
    response = admin.put(f"/api/annotations/{first['id']}/purpose", json={"purpose": "eval"})
    assert response.status_code in (404, 405)
    assert one["group_id"] == two["group_id"]
    assert history(admin, first) == [one]
    assert history(admin, second) == [two]


def test_cannot_confirm_fields_of_a_thread_on_opposite_sides(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    second = annotate(admin, {"thread": first["thread_id"]}, "summary_en", "Summary")
    confirm(admin, first, "train")
    response = admin.post(f"/api/annotations/{second['id']}/confirm", json={"purpose": "eval"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"][0]["match"] == "same_thread"


def test_rejected_purpose_change_is_atomic(admin: TestClient, db_session: Session) -> None:
    first = new_annotation(admin, db_session)
    second = new_annotation(admin, db_session, "two")
    before = confirm(admin, first, "train")
    third = new_annotation(admin, db_session, "three", "Fresh unrelated content")
    response = admin.post(
        "/api/annotations/confirm-batch",
        json={"annotation_ids": [third["id"], second["id"]], "purpose": "eval"},
    )
    assert response.status_code == 409, response.text
    assert history(admin, first) == [before]
    assert history(admin, second) == history(admin, third) == []
    assert confirm(admin, third, "train")["active"]


def test_withdraw_and_reconfirm_preserve_corrections_and_split_key(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    before = confirm(admin, annotation)
    db_session.expire_all()
    split_key = db_session.get_one(AnnotationConfirmation, before["id"]).split_key
    response = admin.post(f"/api/annotations/{annotation['id']}/unconfirm")
    assert response.status_code == 200
    assert response.json()["invalidated_reason"] == "withdrawn"
    result = detail(admin, {"thread": annotation["thread_id"]})
    assert result["category"] == "demo"
    assert result["classification"]["locked_fields"] == ["category"]
    after = confirm(admin, annotation)
    assert after["supersedes_id"] == before["id"]
    assert after["purpose"] == before["purpose"]
    db_session.expire_all()
    assert db_session.get_one(AnnotationConfirmation, after["id"]).split_key == split_key


@pytest.mark.parametrize("action", ["replace", "revoke", "new_field", "new_mail"])
def test_input_or_label_changes_invalidate_confirmation(
    admin: TestClient, db_session: Session, action: str
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "eval")
    data = {"thread": annotation["thread_id"]}
    if action == "replace":
        new = annotate(admin, data, "category", "inquiry")
        assert new["supersedes_id"] == annotation["id"]
    elif action == "revoke":
        revoke(admin, annotation)
    elif action == "new_field":
        annotate(admin, data, "summary_en", "A corrected summary")
    else:
        prepare(
            db_session, reply("<new@x>", at(3, 9), "<one@x>", body_text="Additional information")
        )
    old = history(admin, annotation)[0]
    assert old["active"] is False
    db_session.expire_all()
    row = db_session.get_one(Annotation, annotation["id"])
    assert (row.confirmation_status, row.purpose) == ("pending", None)


def test_forced_cleaning_invalidates_confirmed_input(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation)
    message = db_session.scalar(select(Message).where(Message.thread_id == annotation["thread_id"]))
    message.body_text = "A newly corrected message body."
    db_session.flush()
    clean_messages(db_session, [message.id], rules=load_cleaning_rules(), force=True)
    assert history(admin, annotation)[0]["invalidated_reason"] == "input_changed"


def test_filtering_and_restoring_invalidate_confirmations(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation)
    message = db_session.scalar(select(Message).where(Message.thread_id == annotation["thread_id"]))
    apply_filters(
        db_session,
        [message.id],
        rules=FilterRules(blocked_senders=frozenset({message.from_address})),
        company_domains=COMPANY_DOMAINS,
    )
    assert not history(admin, annotation)[0]["active"]
    confirm(admin, annotation)
    db_session.refresh(message, ["exclusion"])
    response = admin.post(f"/api/exclusions/{message.exclusion.id}/restore")
    assert response.status_code == 200, response.text
    assert not history(admin, annotation)[0]["active"]


def test_merging_opposite_threads_invalidates_both_partitions(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    second = new_annotation(
        admin,
        db_session,
        "two",
        "The invoice has the wrong billing address.",
        field="ask",
        value="Correct invoice",
    )
    confirm(admin, first, "train")
    confirm(admin, second, "eval")
    prepare(
        db_session, reply("<bridge@x>", at(4, 9), "<one@x>", "<two@x>", body_text="Joining threads")
    )
    assert not history(admin, first)[0]["active"]
    assert not history(admin, second)[0]["active"]
    for item, purpose in [(first, "train"), (second, "eval")]:
        response = admin.post(f"/api/annotations/{item['id']}/confirm", json={"purpose": purpose})
        assert response.status_code == 409
        assert response.json()["error"]["details"][0]["code"] == "dataset_group_collision"


def test_admin_only_mutation_and_viewer_history(api: TestClient, db_session: Session) -> None:
    sign_in(api, db_session, UserRole.ADMIN)
    db_session.add(MailGroup(address="sales@example.com", name="Sales"))
    db_session.flush()
    annotation = new_annotation(api, db_session)
    paths = ["confirm", "unconfirm"]
    api.post("/api/auth/logout")
    for path in paths:
        assert api.post(f"/api/annotations/{annotation['id']}/{path}").status_code == 401
    sign_in(api, db_session, UserRole.VIEWER)
    for path in paths:
        assert api.post(f"/api/annotations/{annotation['id']}/{path}").status_code == 403
    assert (
        api.post(
            "/api/annotations/confirm-batch", json={"annotation_ids": [annotation["id"]]}
        ).status_code
        == 403
    )
    assert api.get(f"/api/annotations/{annotation['id']}/confirmations").status_code == 200


def test_invalid_states_and_values(admin: TestClient, db_session: Session) -> None:
    annotation = new_annotation(admin, db_session)
    for invalid in ([], [annotation["id"]] * 101, [0]):
        assert (
            admin.post(
                "/api/annotations/confirm-batch", json={"annotation_ids": invalid}
            ).status_code
            == 422
        )
    for old in ("example", "eval_case"):
        assert (
            admin.post(
                f"/api/annotations/{annotation['id']}/confirm", json={"purpose": old}
            ).status_code
            == 422
        )
    assert admin.post(f"/api/annotations/{annotation['id']}/unconfirm").status_code == 409
    assert (
        admin.post(
            f"/api/annotations/{annotation['id']}/confirm", json={"purpose": "both"}
        ).status_code
        == 422
    )
    assert admin.post("/api/annotations/999999/confirm").status_code == 404
    assert admin.get("/api/annotations/999999/confirmations").status_code == 404
    revoke(admin, annotation)
    assert admin.post(f"/api/annotations/{annotation['id']}/confirm").status_code == 409


def test_confirmation_logs_no_input_or_reason(admin: TestClient, db_session: Session) -> None:
    annotation = new_annotation(admin, db_session)
    with capture_logs() as logs:
        confirm(admin, annotation)
    assert BODY not in str(logs)
    assert "<one@x>" not in str(logs)


def test_body_comparison_handles_chinese_short_and_blank_text() -> None:
    chinese = (
        "我们希望为公司所有部门安排产品演示，并了解单点登录、权限管理、部署方式和安全合规要求。"
        "请提供详细方案及实施时间，以便安排后续采购评审。"
        "另外，我们的技术团队希望了解数据备份、系统集成和日常维护的具体流程，"
        "财务部门也需要正式报价和合同条款，请安排相关负责人参加讨论。"
    )

    def features(body: str) -> dict:
        value = body_fingerprint(body)
        return {
            "message_ids": [],
            "message_keys": [],
            "gmail_threads": [],
            "bodies": [value] if value else [],
        }

    assert (
        duplicate_reason(features(chinese), features(chinese.replace("所有", "各个")))
        == "near_duplicate"
    )
    assert duplicate_reason(features("Short request"), features("Short requests")) is None
    assert duplicate_reason(features(" \n"), features("")) is None
    assert duplicate_reason(features("ＡＢＣ １２３"), features("abc 123")) == "body_fingerprint"


def test_fingerprints_ignore_order_and_internal_reply_boilerplate() -> None:
    one = make_message(id=1, sender_kind=SenderKind.CUSTOMER, body_text=BODY)
    two = make_message(id=2, sender_kind=SenderKind.INTERNAL, body_text="Thanks.")
    thread = Thread(id=1)
    forward = input_fingerprints(thread, [one, two])
    assert forward == input_fingerprints(thread, [two, one])
    assert len(forward["bodies"]) == 1


def test_database_rejects_invalid_purpose_and_duplicate_active_record(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    decision = confirm(admin, annotation)
    db_session.expire_all()
    row = db_session.get_one(AnnotationConfirmation, decision["id"])
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE annotation SET purpose = 'both' WHERE id = :id"), {"id": annotation["id"]}
        )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            AnnotationConfirmation(
                annotation_id=row.annotation_id,
                purpose=row.purpose,
                category=row.category,
                split_key=row.split_key,
                fingerprints=row.fingerprints,
                confirmed_by_id=row.confirmed_by_id,
            )
        )
        db_session.flush()


def test_downgrade_keeps_manual_correction_but_clears_confirmation(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "eval")
    connection = db_session.connection()
    try:
        command.downgrade(alembic_config(connection), "f45a1b2c3d4e")
        # Read just the columns that existed at this revision.
        row = connection.execute(
            select(
                Annotation.new_value,
                Annotation.status,
                Annotation.confirmation_status,
                Annotation.purpose,
            ).where(Annotation.id == annotation["id"])
        ).one()
        assert row.new_value == "demo" and row.status == "active"
        assert (row.confirmation_status, row.purpose) == ("pending", None)
    finally:
        command.upgrade(alembic_config(connection), "head")
        db_session.expire_all()
    assert db_session.get_one(Annotation, annotation["id"]).action == "correct"
    assert detail(admin, {"thread": annotation["thread_id"]})["category"] == "demo"
    assert history(admin, annotation) == []


def test_concurrent_confirmations_cannot_split_duplicate_input(db_engine: Engine) -> None:
    """Separate committed connections exercise the race that row locks alone cannot stop."""
    marker = uuid4().hex.translate(str.maketrans("0123456789", "klmnopqrst"))
    thread_ids: list[int] = []
    user_id = None
    try:
        with Session(db_engine) as session:
            user = AppUser(email=f"confirm-{marker}@example.com", role=UserRole.ADMIN)
            session.add(user)
            session.flush()
            user_id = user.id
            annotation_ids = []
            for index in range(2):
                ids = prepare(
                    session,
                    msg(f"<{marker}-{index}@x>", at(2, 9), body_text=f"Concurrency {marker}"),
                )
                thread_ids.extend(ids)
                annotation = create_annotation(
                    session,
                    ids[0],
                    AnnotationRequest(stage="classification", field="category", value="demo"),
                    user_id=user_id,
                    settings=Settings(_env_file=None),
                )
                annotation_ids.append(annotation.id)
            session.commit()
        barrier = Barrier(2)

        def attempt(index: int) -> str:
            barrier.wait(timeout=10)
            with Session(db_engine) as session:
                try:
                    confirm_annotation(
                        session,
                        annotation_ids[index],
                        user_id=user_id,
                        purpose="train" if index == 0 else "eval",
                    )
                    session.commit()
                    return "confirmed"
                except AppError as exc:
                    session.rollback()
                    assert exc.status_code == 409
                    assert exc.details[0]["code"] == "cross_purpose_duplicate"
                    return "rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt, i) for i in range(2)]
            assert sorted(f.result(timeout=15) for f in futures) == ["confirmed", "rejected"]
        with Session(db_engine) as session:
            active = session.scalars(
                select(AnnotationConfirmation).where(
                    AnnotationConfirmation.annotation_id.in_(annotation_ids),
                    AnnotationConfirmation.active,
                )
            ).all()
            assert len(active) == 1
    finally:
        with Session(db_engine) as session:
            session.execute(delete(Message).where(Message.thread_id.in_(thread_ids)))
            session.execute(delete(Thread).where(Thread.id.in_(thread_ids)))
            if user_id is not None:
                session.execute(delete(AppUser).where(AppUser.id == user_id))
            session.commit()
