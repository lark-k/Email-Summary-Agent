import copy
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.digest.issue import issue_digests
from app.learning.configs import (
    active_config,
    begin_settings_change,
    canonical_json,
    config_hash,
    ensure_active,
    finish_settings_change,
    save_snapshot,
    working_snapshot,
)
from app.llm import FakeLLM, create_llm_client
from app.models import (
    AppSetting,
    Category,
    Classification,
    EffectiveConfig,
    FilterEntry,
    MailGroup,
    Message,
    PipelineVersion,
    PriorityRule,
    RecipientRule,
)
from app.models.enums import (
    DigestPeriod,
    FilterAction,
    FilterTarget,
    Priority,
    SenderKind,
    UserRole,
)
from app.pipeline.run import PipelineConfig, run_pipeline
from tests.api_utils import sign_in
from tests.test_threads import at, msg

SETTINGS = Settings(_env_file=None, company_domains=["example.com"])


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session)
    return api


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def test_hash_is_canonical_and_preserves_meaning() -> None:
    assert canonical_json({"b": "中文", "a": {"z", "x"}}) == '{"a":["x","z"],"b":"中文"}'
    assert config_hash({"a": 1, "b": [2, 3]}) == config_hash({"b": [2, 3], "a": 1})
    assert config_hash({"a": [1, 2]}) != config_hash({"a": [2, 1]})
    assert config_hash({"a": "A"}) != config_hash({"a": "B"})
    with pytest.raises(ValueError):
        canonical_json({"a": float("nan")})


def test_bootstrap_is_idempotent_and_omits_credentials(db_session: Session) -> None:
    first = ensure_active(db_session, SETTINGS)
    again = ensure_active(
        db_session,
        SETTINGS.model_copy(
            update={"llm_api_key": "DO-NOT-STORE", "typesafe_api_key": "ts-DO-NOT-STORE"}
        ),
    )
    assert first.id == again.id
    assert first.content_hash == config_hash(first.snapshot)
    snapshot = canonical_json(first.snapshot)
    assert "DO-NOT-STORE" not in snapshot
    assert "llm_api_key" not in snapshot
    assert "typesafe_api_key" not in snapshot
    assert first.snapshot["model"]["classifier_provider"] == "fake"
    assert first.snapshot["model"]["classifier_model"] == "fake-keywords"
    assert first.example_set_version_id is None
    assert first.snapshot["retrieval"] == {
        "method": "fulltext",
        "limit": 5,
        "min_score": 0.4,
        "per_category": 2,
        "pool": 40,
    }
    assert first.snapshot["evaluation"] == {
        "min_cases_per_category": 20,
        "macro_f1_drop": 0.01,
        "recall_drop": 0.03,
    }
    assert first.snapshot["pipeline"]["prompt_rules"]["instructions"]
    assert first.snapshot["pipeline"]["cleaning_rules"]["quote_headers"]
    assert len(first.snapshot["pipeline"]["categories"]) == 13
    assert db_session.scalar(select(func.count()).select_from(PipelineVersion)) == 1
    assert db_session.scalar(select(func.count()).select_from(EffectiveConfig)) == 1


def test_domain_order_and_duplicates_have_the_same_hash(db_session: Session) -> None:
    a = working_snapshot(db_session, SETTINGS.model_copy(update={"company_domains": ["a", "b"]}))
    b = working_snapshot(
        db_session, SETTINGS.model_copy(update={"company_domains": ["b", "a", "a"]})
    )
    assert config_hash(a) == config_hash(b)


@pytest.mark.parametrize("section", ["pipeline", "model", "priority", "filters", "groups"])
def test_behavior_changes_produce_a_new_immutable_version(
    db_session: Session, section: str
) -> None:
    current = ensure_active(db_session, SETTINGS)
    changed = copy.deepcopy(current.snapshot)
    if section == "pipeline":
        changed[section]["prompt_rules"]["instructions"] += "\nUse careful distinctions."
    elif section == "model":
        changed[section]["llm_temperature"] = 0.2
    elif section == "priority":
        changed[section]["boost"]["enabled"] = True
    elif section == "filters":
        changed[section]["blocked_domains"] = ["ads.example"]
    else:
        changed[section] = [
            {
                "id": 1,
                "address": "sales@example.com",
                "list_id": None,
                "name": "Sales",
                "enabled": True,
            }
        ]
    candidate = save_snapshot(db_session, changed)
    assert candidate.id != current.id
    assert candidate.content_hash != current.content_hash
    assert (candidate.pipeline_version_id != current.pipeline_version_id) == (section == "pipeline")
    assert active_config(db_session).id == current.id


@pytest.mark.parametrize("table", ["pipeline_version", "effective_config"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_database_rejects_snapshot_mutation(
    db_session: Session, table: str, operation: str
) -> None:
    ensure_active(db_session, SETTINGS)
    sql = (
        f"UPDATE {table} SET snapshot = '{{}}'::jsonb"
        if operation == "UPDATE"
        else f"DELETE FROM {table}"
    )
    with (
        pytest.raises(IntegrityError, match="snapshots cannot be changed"),
        db_session.begin_nested(),
    ):
        db_session.execute(text(sql))


def test_settings_edit_keeps_current_and_noop_reuses_version(
    admin: TestClient, db_session: Session
) -> None:
    before = admin.get("/api/configs").json()["active"]
    assert (
        admin.patch("/api/settings/general", json={"company_domains": ["corp.example"]}).status_code
        == 200
    )
    first = admin.get("/api/configs").json()
    assert first["active"] == before
    assert first["candidate"]["snapshot"]["company_domains"] == ["corp.example"]
    assert (
        admin.patch("/api/settings/general", json={"company_domains": ["corp.example"]}).status_code
        == 200
    )
    assert admin.get("/api/configs").json()["candidate"]["id"] == first["candidate"]["id"]
    assert admin.patch("/api/settings/general", json={"company_domains": None}).status_code == 200
    assert admin.get("/api/configs").json()["candidate"] is None
    assert db_session.scalar(select(func.count()).select_from(EffectiveConfig)) == 2


def test_invalid_edits_and_viewers_do_not_create_candidates(
    api: TestClient, db_session: Session
) -> None:
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.post("/api/configs/candidates/from-settings").status_code == 403
    assert api.patch("/api/settings/general", json={"company_domains": []}).status_code == 403
    assert db_session.scalar(select(func.count()).select_from(EffectiveConfig)) == 0
    assert api.get("/api/configs").status_code == 403


def test_bad_request_does_not_leave_a_partial_snapshot(
    admin: TestClient, db_session: Session
) -> None:
    assert (
        admin.patch("/api/settings/general", json={"company_domains": ["bad domain"]}).status_code
        == 422
    )
    assert admin.patch("/api/settings/groups/999999", json={"name": "Missing"}).status_code == 404
    assert db_session.scalar(select(func.count()).select_from(EffectiveConfig)) == 0


def test_file_and_model_edits_are_candidates(admin: TestClient, app: Any) -> None:
    before = admin.get("/api/configs").json()["active"]
    app.state.settings = app.state.settings.model_copy(update={"llm_model": "candidate-model"})
    response = admin.post("/api/configs/candidates/from-settings")
    assert response.status_code == 201, response.text
    state = admin.get("/api/configs").json()
    assert state["active"] == before
    assert state["candidate"]["snapshot"]["model"]["llm_model"] == "candidate-model"
    refused = admin.post("/api/configs/activate")
    assert refused.status_code == 422
    assert admin.get("/api/configs").json()["active"]["id"] == before["id"]


def test_pipeline_uses_current_values_and_records_the_same_hash(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    group = MailGroup(address="sales@example.com", name="Sales")
    db_session.add(group)
    db_session.flush()
    current = begin_settings_change(db_session, SETTINGS)
    group.address, group.name = "candidate@example.com", "Candidate"
    db_session.add(AppSetting(id=1, company_domains=["customer.example"]))
    db_session.add(
        FilterEntry(action=FilterAction.BLOCK, target=FilterTarget.DOMAIN, value="customer.example")
    )
    rule = db_session.scalar(
        select(PriorityRule).join(Category).where(Category.code == "quote_new")
    )
    rule.priority = Priority.HIGH
    candidate = finish_settings_change(db_session, SETTINGS, user_id=None)
    assert candidate.id != current.id
    recorder = RecordingFake()
    changed_settings = SETTINGS.model_copy(
        update={"classification_max_messages": 1, "low_confidence_threshold": 1.0}
    )
    report = run_pipeline(
        factory,
        [msg("<config@x>", at(2, 9), body_text="Please send a quote.")],
        config=PipelineConfig.from_settings(changed_settings),
        client=recorder,
    )
    assert report.complete and report.classification.classified == 1
    message = db_session.scalars(
        select(Message).where(Message.rfc_message_id == "<config@x>")
    ).one()
    db_session.refresh(message)
    assert message.sender_kind == SenderKind.CUSTOMER
    assert message.exclusion is None
    assert [link.mail_group_id for link in message.group_links] == [group.id]
    row = db_session.scalars(
        select(Classification).where(Classification.thread_id == message.thread_id)
    ).one()
    assert (row.effective_config_id, row.effective_config_hash) == (
        current.id,
        current.content_hash,
    )
    assert recorder.configs == [current.snapshot]
    assert row.priority == Priority.MEDIUM
    assert row.needs_review is False
    from app.admin.threads import thread_detail

    detail = thread_detail(db_session, message.thread_id)
    assert [(g.address, g.name) for g in detail.groups] == [("sales@example.com", "Sales")]
    db_session.add(
        RecipientRule(name="Daily", period=DigestPeriod.DAILY, recipients=["admin@example.com"])
    )
    db_session.flush()
    digest = issue_digests(
        db_session,
        DigestPeriod.DAILY,
        date(2026, 11, 2),
        tz=ZoneInfo("Asia/Shanghai"),
        console_url="http://localhost:5180",
        now=at(3, 8),
        settings=changed_settings,
    )[0]
    assert (digest.effective_config_id, digest.effective_config_hash) == (
        current.id,
        current.content_hash,
    )
    item = digest.content["sections"][0]["categories"][0]["items"][0]
    assert item["effective_config_hash"] == current.content_hash
    assert item["groups"] == [{"address": "sales@example.com", "name": "Sales"}]


class RecordingFake(FakeLLM):
    def __init__(self) -> None:
        self.configs: list[dict] = []

    def classify(self, request: Any, *, errors: Any = ()) -> Any:
        self.configs.append(request.processing_config)
        return super().classify(request, errors=errors)


def test_database_rejects_mismatched_result_hash(db_session: Session) -> None:
    current = ensure_active(db_session, SETTINGS)
    # Use a real classification so the other foreign keys/fields are valid.
    from tests.api_utils import seed_threads

    seed_threads(db_session)
    row = db_session.scalar(select(Classification).limit(1))
    with pytest.raises(IntegrityError, match="id and hash do not match"), db_session.begin_nested():
        db_session.execute(
            update(Classification)
            .where(Classification.id == row.id)
            .values(effective_config_id=current.id, effective_config_hash="0" * 64)
        )


def test_config_changes_take_the_global_lock_before_rows(
    db_engine: Engine, db_session: Session
) -> None:
    begin_settings_change(db_session, SETTINGS)
    with Session(db_engine) as other:
        other.execute(text("SET LOCAL lock_timeout = '100ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            begin_settings_change(other, SETTINGS)
        other.rollback()


def test_config_endpoints_require_sign_in(api: TestClient) -> None:
    assert api.get("/api/configs").status_code == 401
    assert api.post("/api/configs/candidates/from-settings").status_code == 401


def test_cli_group_edits_after_bootstrap_are_candidates(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    from app.pipeline.ingest import GroupDirectory
    from tests.test_cli import run

    assert run(factory, "groups", "add", "sales@example.com", "--name", "Sales")[0] == 0
    current = ensure_active(db_session, SETTINGS)
    assert run(factory, "groups", "add", "new@example.com", "--name", "New")[0] == 0
    from app.models import ConfigState

    state = db_session.get_one(ConfigState, 1, populate_existing=True)
    assert state.active_id == current.id and state.candidate_id is not None
    assert set(GroupDirectory.load(db_session).by_address) == {"sales@example.com"}


def test_filter_crud_only_moves_candidate_pointer(admin: TestClient) -> None:
    current = admin.get("/api/configs").json()["active"]
    entry = admin.post(
        "/api/settings/filters",
        json={"action": "block", "target": "domain", "value": "ads.example"},
    ).json()
    state = admin.get("/api/configs").json()
    assert state["active"] == current
    assert state["candidate"]["snapshot"]["filters"]["blocked_domains"] == ["ads.example"]
    assert (
        admin.patch(
            f"/api/settings/filters/{entry['id']}", json={"value": "news.example"}
        ).status_code
        == 200
    )
    state = admin.get("/api/configs").json()
    assert state["candidate"]["snapshot"]["filters"]["blocked_domains"] == ["news.example"]
    assert admin.delete(f"/api/settings/filters/{entry['id']}").status_code == 204
    assert admin.get("/api/configs").json()["candidate"] is None


def test_restart_keeps_active_files_and_provider(
    db_session: Session, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    prompt = tmp_path / "prompt.toml"
    prompt.write_text("instructions = 'Active instructions'\n", encoding="utf-8")
    settings = SETTINGS.model_copy(update={"llm_prompt_file": prompt})
    current = ensure_active(db_session, settings)
    prompt.write_text("[invalid TOML", encoding="utf-8")
    bad_cleaning = tmp_path / "missing.toml"
    changed = settings.model_copy(
        update={"llm_provider": "openai", "cleaning_rules_file": bad_cleaning}
    )
    client = create_llm_client(changed, factory, effective_config=current.snapshot)
    assert isinstance(client, FakeLLM)
    recorder = RecordingFake()
    result = run_pipeline(
        factory,
        [msg("<pinned@x>", at(2, 9), body_text="Quote please")],
        config=PipelineConfig.from_settings(changed),
        client=recorder,
    )
    assert result.complete and result.classification.classified == 1
    assert recorder.configs[0]["pipeline"]["prompt_rules"]["instructions"] == "Active instructions"


def test_populated_downgrade_preserves_results_and_clears_unavailable_config(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    from alembic import command

    from tests.db_utils import alembic_config

    run_pipeline(
        factory,
        [msg("<migration@x>", at(2, 9), body_text="Quote please")],
        config=PipelineConfig.from_settings(SETTINGS),
        client=FakeLLM(),
    )
    db_session.add(
        RecipientRule(name="Daily", period=DigestPeriod.DAILY, recipients=["admin@example.com"])
    )
    db_session.flush()
    digest = issue_digests(
        db_session,
        DigestPeriod.DAILY,
        date(2026, 11, 2),
        tz=ZoneInfo("Asia/Shanghai"),
        console_url="http://localhost:5180",
        now=at(3, 8),
        settings=SETTINGS,
    )[0]
    original = digest.content
    connection = db_session.connection()
    try:
        command.downgrade(alembic_config(connection), "a0d0b7b5dad3")
        row = connection.execute(
            text("SELECT effective_config_id, content FROM digest WHERE id = :id"),
            {"id": digest.id},
        ).one()
        assert row.effective_config_id is None and row.content == original
        assert connection.execute(text("SELECT summary_en FROM classification")).scalar()
    finally:
        command.upgrade(alembic_config(connection), "head")
        db_session.expire_all()
    assert db_session.get_one(type(digest), digest.id).content == original
