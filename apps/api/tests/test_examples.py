import copy

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.errors import AppError
from app.learning.confirmations import confirm_annotation
from app.learning.examples import generate_example, set_examples
from app.learning.redaction import RedactionPolicy
from app.models import (
    Annotation,
    ConfigState,
    EffectiveConfig,
    Example,
    ExampleSetMember,
    ExampleSetVersion,
    Message,
    Thread,
)
from app.models.enums import UserRole
from app.pipeline.cleaning import clean_messages, load_cleaning_rules
from app.pipeline.filters import FilterRules, apply_filters
from tests.api_utils import sign_in
from tests.db_utils import alembic_config
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_annotations_api import annotate, revoke
from tests.test_classify import prepare
from tests.test_threads import COMPANY_DOMAINS, at, internal, reply

SETTINGS = Settings(_env_file=None)


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def items(api: TestClient, version_id: int | None = None) -> list[dict]:
    params = {} if version_id is None else {"example_set_version_id": version_id}
    response = api.get("/api/examples", params=params)
    assert response.status_code == 200, response.text
    # Membership moves with the configurations; the management tests check it.
    return [
        {key: value for key, value in item.items() if key not in {"in_active", "in_candidate"}}
        for item in response.json()["items"]
    ]


def configs(api: TestClient) -> dict:
    response = api.get("/api/configs")
    assert response.status_code == 200, response.text
    return response.json()


def version(api: TestClient) -> int:
    return configs(api)["candidate"]["example_set_version_id"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Contact jane.doe+sales@example.org now", "Contact [EMAIL] now"),
        ("Call +1 (202) 555-0199", "Call [PHONE]"),
        ("13812345678 13912345678", "[PHONE]"),
        ("电话13812345678，请联系", "电话[PHONE],请联系"),
        ("账号abc123", "账号[ACCOUNT]"),
        ("账户alice", "账户[ACCOUNT]"),
        ("Account no. AB-123", "Account no. [ACCOUNT]"),
        ("Account number is 4111-1111", "Account number is [ACCOUNT]"),
        ("acct: alice", "acct: [ACCOUNT]"),
        ("订单号SO123，请核对", "订单号[ORDER],请核对"),
        ("order number: SO-123", "order number: [ORDER]"),
        ("PO #998877", "PO #[ORDER]"),
        ("ｊａｎｅ＠ｅｘａｍｐｌｅ．ｃｏｍ", "[EMAIL]"),
        ("jo\u200bn@example.com", "[EMAIL]"),
        ("order more licenses for 25 seats", "order more licenses for 25 seats"),
        ("account management on 2026-11-13", "account management on 2026-11-13"),
    ],
)
def test_redaction(source: str, expected: str) -> None:
    assert RedactionPolicy().redact(source) == expected


@pytest.mark.parametrize(
    ("flag", "source"),
    [
        ("email", "a@example.com"),
        ("phone", "+1 202 555 0199"),
        ("account", "账号abc123"),
        ("order", "订单号SO123"),
    ],
)
def test_each_mask_is_configurable(flag: str, source: str) -> None:
    assert RedactionPolicy(**{flag: False}).redact(source) == source
    assert RedactionPolicy().redact(source) != source


def test_confirmation_generates_minimal_redacted_candidate_only(
    admin: TestClient, db_session: Session
) -> None:
    original = configs(admin)["active"]
    annotation = new_annotation(
        admin, db_session, body="Request a demo. Contact jane@example.com, account: AB123."
    )
    thread = db_session.get_one(Thread, annotation["thread_id"])
    thread.subject = "Demo for jane@example.com"
    db_session.flush()
    with capture_logs() as logs:
        decision = confirm(admin, annotation, "train")
    (sample,) = items(admin)
    assert sample["confirmation_id"] == decision["id"]
    assert sample["category"] == "demo"
    assert sample["text"] == "Request a demo. Contact [EMAIL], account: [ACCOUNT]"
    assert sample["subject"] == "Demo for [EMAIL]"
    assert sample["reason"] is None
    assert "jane@example.com" not in str(logs)
    state = configs(admin)
    assert state["active"] == original
    assert state["candidate"]["example_set_version_id"] is not None
    assert state["candidate"]["snapshot"]["pipeline"] == original["snapshot"]["pipeline"]
    snapshot = admin.get(f"/api/example-sets/{version(admin)}").json()
    assert snapshot["usable_example_ids"] == [sample["id"]]
    assert snapshot["snapshot"]["members"] == [
        {"example_id": sample["id"], "content_hash": sample["content_hash"]}
    ]
    assert "Request a demo" not in str(snapshot["snapshot"])
    assert confirm(admin, annotation, "train")["id"] == decision["id"]
    assert items(admin) == [sample]
    built = admin.post(f"/api/examples/from-confirmation/{decision['id']}")
    assert built.status_code == 200 and built.json() == sample
    assert version(admin) == state["candidate"]["example_set_version_id"]


def test_reason_requires_explicit_opt_in_and_creates_a_revision(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    annotation = annotate(
        admin,
        {"thread": first["thread_id"]},
        "category",
        "demo",
        reason="请联系jane@example.com，订单号SO123，电话13812345678",
    )
    decision = confirm(admin, annotation, "train")
    before = version(admin)
    (original,) = items(admin, before)
    response = admin.post(
        f"/api/examples/from-confirmation/{decision['id']}", json={"include_reason": True}
    )
    assert response.status_code == 200, response.text
    sample = response.json()
    assert sample["id"] != original["id"]
    assert sample["reason"]["stage"] == "classification"
    assert sample["reason"]["field"] == "category"
    assert "example.com" not in sample["reason"]["note"]
    assert "SO123" not in sample["reason"]["note"]
    assert "13812345678" not in sample["reason"]["note"]
    assert items(admin, before) == [original]
    assert items(admin, version(admin)) == [sample]


def test_eval_pending_and_missing_sources_cannot_build(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    decision = confirm(admin, annotation, "eval")
    assert items(admin) == [] and configs(admin)["candidate"] is None
    assert admin.post(f"/api/examples/from-confirmation/{decision['id']}").status_code == 409
    assert admin.post("/api/examples/from-confirmation/999999999").status_code == 404
    assert admin.post(f"/api/annotations/{annotation['id']}/unconfirm").status_code == 200
    assert admin.post(f"/api/examples/from-confirmation/{decision['id']}").status_code == 409


def test_raw_body_is_never_used_when_cleaned_source_is_unavailable(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session, body="Raw secret abc@example.com")
    message = db_session.scalar(select(Message).where(Message.thread_id == annotation["thread_id"]))
    message.cleaned_body = None
    db_session.flush()
    decision = confirm(admin, annotation, "train")
    assert decision["active"] and items(admin) == []
    response = admin.post(f"/api/examples/from-confirmation/{decision['id']}")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"][0]["code"] == "example_cleaned_input_required"


def test_policy_revision_masks_before_truncation_and_keeps_old_version(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session, body="A" * 90 + " jane@example.com " + "B" * 100)
    decision = confirm(admin, annotation, "train")
    old = version(admin)
    (old_sample,) = items(admin, old)
    settings = SETTINGS.model_copy(update={"example_max_chars": 100})
    sample = generate_example(
        db_session, decision["id"], settings=settings, user_id=annotation["created_by_id"]
    )
    db_session.flush()
    assert len(sample.text) == 100
    assert "jane" not in sample.text and "example.com" not in sample.text
    assert sample.redaction_policy["max_chars"] == 100
    assert items(admin, old) == [old_sample]


def test_internal_messages_and_signatures_are_not_stored(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(
        admin, db_session, body="Please arrange a demo.\n-- \nSignature Secret"
    )
    prepare(
        db_session,
        internal("<staff@x>", at(2, 10), "<one@x>", body_text="Internal confidential pricing"),
    )
    confirm(admin, annotation, "train")
    (sample,) = items(admin)
    assert "Signature Secret" not in sample["text"]
    assert "Internal confidential" not in sample["text"]
    assert "Please arrange a demo" in sample["text"]


@pytest.mark.parametrize("operation", ["withdraw", "revoke", "replace", "new_mail"])
def test_source_invalidation_disables_historical_versions_immediately(
    admin: TestClient, db_session: Session, operation: str
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "train")
    old = version(admin)
    old_snapshot = copy.deepcopy(admin.get(f"/api/example-sets/{old}").json()["snapshot"])
    if operation == "withdraw":
        assert admin.post(f"/api/annotations/{annotation['id']}/unconfirm").status_code == 200
    elif operation == "revoke":
        revoke(admin, annotation)
    elif operation == "replace":
        annotate(admin, {"thread": annotation["thread_id"]}, "category", "inquiry")
    else:
        prepare(db_session, reply("<new@x>", at(2, 11), "<one@x>", body_text="More details"))
    assert items(admin, old) == []
    assert set_examples(db_session, old) == []
    historical = admin.get(f"/api/example-sets/{old}").json()
    assert historical["snapshot"] == old_snapshot
    assert historical["usable_example_ids"] == []
    assert version(admin) != old
    assert items(admin, version(admin)) == []


def test_no_conversion_to_training_and_settings_preserve_dataset(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "eval")
    response = admin.put(f"/api/annotations/{annotation['id']}/purpose", json={"purpose": "train"})
    assert response.status_code in (404, 405)
    assert admin.post(f"/api/annotations/{annotation['id']}/unconfirm").is_success
    assert (
        admin.post(
            f"/api/annotations/{annotation['id']}/confirm", json={"purpose": "train"}
        ).status_code
        == 409
    )
    assert items(admin) == []
    confirm(admin, new_annotation(admin, db_session, "another", "Need an updated quote."), "train")
    (sample,) = items(admin)
    before = version(admin)
    response = admin.post(
        "/api/settings/filters",
        json={"action": "block", "target": "domain", "value": "ads.example"},
    )
    assert response.status_code == 201, response.text
    assert version(admin) == before
    assert items(admin, before) == [sample]


def test_new_threads_extend_candidate_without_changing_previous_members(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    confirm(admin, first, "train")
    before = version(admin)
    old = admin.get(f"/api/example-sets/{before}").json()
    baseline = configs(admin)["active"]
    second = new_annotation(admin, db_session, "two", "Renew the support contract next year.")
    confirm(admin, second, "train")
    after = version(admin)
    assert after != before
    assert len(items(admin, after)) == 2
    assert admin.get(f"/api/example-sets/{before}").json() == old
    assert configs(admin)["active"] == baseline


def test_multiple_fields_use_one_revision_and_withdrawal_preserves_other_confirmation(
    admin: TestClient, db_session: Session
) -> None:
    first = new_annotation(admin, db_session)
    second = annotate(admin, {"thread": first["thread_id"]}, "summary_en", "Wants a demo")
    confirm(admin, first, "train")
    before = version(admin)
    confirm(admin, second, "train")
    after = version(admin)
    (newest,) = items(admin, after)
    assert newest["confirmation_id"] != items(admin, before)[0]["confirmation_id"]
    assert len(items(admin)) == 2
    assert admin.post(f"/api/annotations/{first['id']}/unconfirm").status_code == 200
    assert items(admin, before) == []
    assert items(admin, after) == [newest]
    assert version(admin) == after


@pytest.mark.parametrize("operation", ["clean", "filter", "merge"])
def test_pipeline_input_changes_remove_samples_from_old_versions(
    admin: TestClient, db_session: Session, operation: str
) -> None:
    first = new_annotation(admin, db_session)
    confirm(admin, first, "train")
    before = version(admin)
    message = db_session.scalar(select(Message).where(Message.thread_id == first["thread_id"]))
    if operation == "clean":
        message.body_text = "Corrected source contents"
        db_session.flush()
        clean_messages(db_session, [message.id], rules=load_cleaning_rules(), force=True)
    elif operation == "filter":
        apply_filters(
            db_session,
            [message.id],
            rules=FilterRules(blocked_senders=frozenset({message.from_address})),
            company_domains=COMPANY_DOMAINS,
        )
    else:
        second = new_annotation(admin, db_session, "two", "Need a corrected invoice.")
        confirm(admin, second, "eval")
        prepare(
            db_session,
            reply(
                "<merge@x>", at(4, 9), "<one@x>", "<two@x>", body_text="Joining the two requests"
            ),
        )
    assert items(admin, before) == []
    assert items(admin, version(admin)) == []


def test_message_limit_selects_recent_customer_context(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session, body="Old request details")
    prepare(db_session, reply("<latest@x>", at(2, 11), "<one@x>", body_text="Latest demo request"))
    decision = confirm(admin, annotation, "train")
    sample = generate_example(
        db_session,
        decision["id"],
        settings=SETTINGS.model_copy(update={"example_max_messages": 1}),
        user_id=annotation["created_by_id"],
    )
    assert sample.text == "Latest demo request"


def test_old_confirmation_can_be_explicitly_built_and_changed_input_rejected(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    decision = confirm_annotation(
        db_session, annotation["id"], user_id=annotation["created_by_id"], purpose="train"
    )
    assert items(admin) == []
    built = admin.post(f"/api/examples/from-confirmation/{decision.id}")
    assert built.status_code == 200, built.text
    message = db_session.scalar(select(Message).where(Message.thread_id == annotation["thread_id"]))
    message.cleaned_body = "Changed without confirmation"
    db_session.flush()
    with pytest.raises(AppError) as error:
        generate_example(
            db_session, decision.id, settings=SETTINGS, user_id=annotation["created_by_id"]
        )
    assert error.value.details[0]["code"] == "confirmation_input_changed"


def test_database_guards_immutable_data_and_declared_members(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "train")
    (sample,) = items(admin)
    version_id = version(admin)
    statements = [
        update(Example).where(Example.id == sample["id"]).values(text="tampered"),
        update(ExampleSetVersion).where(ExampleSetVersion.id == version_id).values(snapshot={}),
        delete(ExampleSetVersion).where(ExampleSetVersion.id == version_id),
        update(ExampleSetMember)
        .where(ExampleSetMember.example_set_version_id == version_id)
        .values(position=99),
        delete(ExampleSetMember).where(ExampleSetMember.example_set_version_id == version_id),
    ]
    for statement in statements:
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(statement)
    with pytest.raises(IntegrityError, match="does not match"), db_session.begin_nested():
        db_session.add(
            ExampleSetVersion(content_hash="f" * 64, snapshot={"schema_version": 1, "members": []})
        )
        db_session.flush()
        empty = db_session.scalar(
            select(ExampleSetVersion).where(ExampleSetVersion.content_hash == "f" * 64)
        )
        db_session.add(
            ExampleSetMember(example_set_version_id=empty.id, example_id=sample["id"], position=0)
        )
        db_session.flush()
    # Deletion of the source removes its text and membership, retaining metadata only.
    db_session.execute(delete(Annotation).where(Annotation.id == annotation["id"]))
    assert db_session.scalar(select(func.count()).select_from(Example)) == 0
    assert db_session.scalar(select(func.count()).select_from(ExampleSetMember)) == 0


def test_example_api_permissions_and_paging(api: TestClient, db_session: Session) -> None:
    assert api.get("/api/examples").status_code == 401
    assert api.get("/api/example-sets/1").status_code == 401
    assert api.post("/api/examples/from-confirmation/1").status_code == 401
    sign_in(api, db_session, UserRole.ADMIN)
    first = new_annotation(api, db_session)
    decision = confirm(api, first, "train")
    second = new_annotation(api, db_session, "second", "Need license renewal for next year.")
    confirm(api, second, "train")
    result = api.get("/api/examples", params={"page_size": 1}).json()
    assert len(result["items"]) == 1 and result["total"] == 2
    assert api.get("/api/examples?example_set_version_id=999999999").status_code == 404
    assert api.get("/api/example-sets/999999999").status_code == 404
    version_id = version(api)
    api.post("/api/auth/logout")
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.get("/api/examples").status_code == 403
    assert api.get(f"/api/example-sets/{version_id}").status_code == 403
    assert api.post(f"/api/examples/from-confirmation/{decision['id']}").status_code == 403


def test_populated_downgrade_preserves_corrections_and_baseline(
    admin: TestClient, db_session: Session
) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "train")
    baseline = configs(admin)["active"]
    connection = db_session.connection()
    try:
        command.downgrade(alembic_config(connection), "7d5e4ea9f869")
        assert connection.execute(text("SELECT category_id FROM classification")).scalar()
        assert (
            connection.execute(
                text("SELECT new_value FROM annotation WHERE id = :id"), {"id": annotation["id"]}
            ).scalar()
            == "demo"
        )
        assert (
            connection.execute(
                text("SELECT content_hash FROM effective_config WHERE id = :id"),
                {"id": baseline["id"]},
            ).scalar()
            == baseline["content_hash"]
        )
        assert connection.execute(text("SELECT candidate_id FROM config_state")).scalar() is None
    finally:
        command.upgrade(alembic_config(connection), "head")
        db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(Example)) == 0


def test_downgrade_refuses_active_example_config(admin: TestClient, db_session: Session) -> None:
    annotation = new_annotation(admin, db_session)
    confirm(admin, annotation, "train")
    state = db_session.get_one(ConfigState, 1, populate_existing=True)
    state.active_id = state.candidate_id
    state.candidate_id = None
    db_session.flush()
    with pytest.raises(IntegrityError, match="active or referenced"), db_session.begin_nested():
        command.downgrade(alembic_config(db_session.connection()), "7d5e4ea9f869")
    assert db_session.get_one(Annotation, annotation["id"]).new_value == "demo"
    assert db_session.get_one(EffectiveConfig, state.active_id).example_set_version_id is not None
    assert items(admin)
