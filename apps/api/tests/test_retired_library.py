"""Original snapshots are immutable, including ones from before dual classification."""

import json
import re
from copy import deepcopy

import pytest
from alembic import command
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError

from app.learning.batch import BatchLimits
from app.learning.configs import config_hash, ensure_active, processing_config
from app.learning.eval_cases import run_evaluation
from app.learning.reprocess import run_reprocess
from app.llm import FakeLLM, create_llm_client
from app.models import (
    AnnotationConfirmation,
    ConfigAudit,
    EffectiveConfig,
    EvalResult,
    LicenseTask,
    ReprocessProposal,
)
from app.pipeline import inference
from app.pipeline.classify import ClassificationPolicy, classify_threads
from app.pipeline.workflow_config import Workflows
from tests.api_utils import sign_in
from tests.db_utils import alembic_config
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import Recorder, prepare, quote
from tests.test_reprocess import END, START
from tests.test_threads import at, msg
from tests.test_workflows import Models, run

RETIRED = {"example_set_version_id", "embedding", "retrieval"}


def legacy_snapshot(current, version):
    data = deepcopy(current.snapshot)
    data.pop("workflows")
    data.update(
        example_set_version_id=version, embedding={"model": "retired"}, retrieval={"limit": 2}
    )
    data["model"].update(classifier_provider="jev", classifier_model="old-model")
    return data


def assert_supported(snapshot):
    assert not RETIRED.intersection(snapshot)
    assert not {"classifier_provider", "classifier_model"}.intersection(snapshot["model"])
    assert snapshot["workflows"] == Workflows().model_dump(mode="json")


@pytest.fixture
def historical_setup(api, db_session, monkeypatch):
    sign_in(api, db_session)
    settings = api.app.state.settings
    current = ensure_active(db_session, settings)
    data = legacy_snapshot(current, 31)
    original = EffectiveConfig(
        pipeline_version_id=current.pipeline_version_id,
        content_hash=config_hash(data),
        snapshot=data,
    )
    db_session.add(original)
    db_session.flush()
    db_session.add(
        ConfigAudit(
            action="activate", from_config_id=original.id, to_config_id=current.id, reasons=[]
        )
    )
    models = Models()
    monkeypatch.setattr(inference, "_local", models)
    return current, original, models


def test_rollback_preserves_history_results_and_pending_state(api, db_session, historical_setup):
    current, original, models = historical_setup
    data = deepcopy(original.snapshot)
    settings = api.app.state.settings
    prepare(db_session, quote())
    assert run(db_session, current).classified == 1
    db_session.flush()
    saved = text("SELECT to_jsonb(c) FROM classification c ORDER BY id")
    before = db_session.scalars(saved).all()
    assert len(before) == 1
    history = api.get("/api/configs/history").json()
    assert history["previous"][0]["content_hash"] == original.content_hash
    diff = api.get("/api/configs/diff", params={"base_id": original.id, "target_id": current.id})
    assert diff.status_code == 200 and diff.json()["base"]["id"] == original.id
    assert all(change["path"][0] not in RETIRED for change in diff.json()["changes"])

    settings.classification_url = "http://classifiers:8090"
    response = api.post("/api/configs/rollback", json={"effective_config_id": original.id})
    assert response.status_code == 200, response.text
    active = response.json()["active"]
    assert (active["id"], active["content_hash"]) == (original.id, config_hash(data))
    assert_supported(active["snapshot"])
    assert api.get("/api/configs").json()["active"] == active
    assert (
        api.get("/api/settings/classification").json()["active"] == active["snapshot"]["workflows"]
    )
    db_session.expire_all()
    selected = processing_config(db_session, settings)
    assert selected.snapshot == data and selected.id == original.id
    assert db_session.scalars(saved).all() == before
    assert run(db_session, selected).cached == 1
    assert not models.calls and not db_session.scalar(select(LicenseTask))
    assert db_session.scalars(saved).all() == before

    captured = api.post("/api/configs/candidates/from-settings")
    assert captured.status_code == 201 and captured.json()["id"] == original.id
    assert api.get("/api/configs").json()["candidate"] is None
    edit = api.patch("/api/settings/general", json={"company_domains": ["internal.example"]})
    assert edit.status_code == 200
    staged = api.get("/api/configs").json()
    assert staged["active"]["id"] == original.id
    assert_supported(staged["candidate"]["snapshot"])
    assert staged["candidate"]["snapshot"]["company_domains"] == ["internal.example"]


def test_all_three_paths_use_only_workflow_predictions(api, db_session, historical_setup):
    current, original, models = historical_setup
    data = deepcopy(original.snapshot)
    settings = api.app.state.settings
    prepare(db_session, quote())
    assert run(db_session, current).classified == 1
    db_session.flush()
    saved = text("SELECT to_jsonb(c) FROM classification c ORDER BY id")
    before = db_session.scalars(saved).all()
    response = api.post("/api/configs/rollback", json={"effective_config_id": original.id})
    assert response.status_code == 200
    selected = processing_config(db_session, settings)
    assert selected.id == original.id
    case = new_annotation(api, db_session, key="holdout")
    confirm(api, case, "eval")
    client = create_llm_client(settings, effective_config=selected.snapshot)
    assert isinstance(client, FakeLLM)
    recorder = Recorder()
    limits = BatchLimits(10, 1, 1024)
    statements = []

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record_sql)
    try:
        evaluation = run_evaluation(db_session, client=recorder, effective=selected, limits=limits)
        assert evaluation.status == "succeeded"
        assert models.calls == {"platform": 1, "license": 1}
        assert set(db_session.scalars(select(EvalResult)).one().predictions) == {
            "platform",
            "license",
        }
        rerun = run_reprocess(
            db_session, start=START, end=END, client=recorder, effective=selected, limits=limits
        )
        assert rerun.status == "succeeded" and rerun.processed_count == 2
        assert models.calls == {"platform": 3, "license": 3}
        proposals = db_session.scalars(select(ReprocessProposal)).all()
        assert len(proposals) == 2
        assert all(set(p.proposed["predictions"]) == {"platform", "license"} for p in proposals)
        assert not db_session.scalar(select(LicenseTask))
        assert db_session.scalars(saved).first() == before[0]
        ids = prepare(
            db_session,
            msg("<fresh@x>", at(4, 9), subject="Fresh inquiry", body_text="A new question"),
        )
        live = classify_threads(
            db_session, ids, effective=selected, client=recorder, policy=ClassificationPolicy()
        )
        assert live.classified == 1 and live.license_classified == live.classified
        assert models.calls == {"platform": 4, "license": 4}
    finally:
        event.remove(connection, "before_cursor_execute", record_sql)
    assert statements and not any(
        re.search(
            r"\b(?:example|example_set_member|example_set_version|examples_used|example_set_version_id)\b",
            sql,
            re.I,
        )
        for sql in statements
    )
    assert len(recorder.requests) == 4
    for request in recorder.requests:
        assert_supported(request.processing_config)
    assert selected.snapshot == data


def test_upgrade_protects_a_hold_then_retires_only_derived_data(api, db_session):
    sign_in(api, db_session)
    current = ensure_active(db_session, api.app.state.settings)
    item = new_annotation(api, db_session)
    confirmation = confirm(api, item, "train")
    conn = db_session.connection()
    config = alembic_config(conn)
    command.downgrade(config, "b49e61a49fd2")
    try:
        version = conn.scalar(
            text("""
            WITH sample AS (
                INSERT INTO example (confirmation_id, thread_id, category, text, redaction_policy,
                                     content_hash, created_by_id)
                SELECT id, :tid, category, 'redacted fixture', '{}', repeat('a',64), confirmed_by_id
                FROM annotation_confirmation WHERE id = :cid
                RETURNING id, content_hash
            )
            INSERT INTO example_set_version (content_hash, snapshot)
            SELECT repeat('b',64), jsonb_build_object('members', jsonb_build_array(
                jsonb_build_object('example_id',id,'content_hash',content_hash)
            )) FROM sample RETURNING id
        """),
            {"cid": confirmation["id"], "tid": item["thread_id"]},
        )
        conn.execute(
            text("INSERT INTO example_set_member SELECT :version, id, 0 FROM example"),
            {"version": version},
        )
        data = legacy_snapshot(current, version)
        digest = config_hash(data)
        legacy_id = conn.scalar(
            text("""
            INSERT INTO effective_config
                (pipeline_version_id, content_hash, snapshot, example_set_version_id)
            VALUES (:pid, :hash, CAST(:snapshot AS jsonb), :version) RETURNING id
        """),
            {
                "pid": current.pipeline_version_id,
                "hash": digest,
                "snapshot": json.dumps(data),
                "version": version,
            },
        )
        conn.execute(text("UPDATE config_state SET active_id = :id"), {"id": legacy_id})
        conn.execute(
            text("""
            INSERT INTO legal_hold (thread_id, expires_on, reason)
            VALUES (:tid,CURRENT_DATE + 1,'test retention')
        """),
            {"tid": item["thread_id"]},
        )
        with pytest.raises(DBAPIError, match="under active legal hold"), conn.begin_nested():
            command.upgrade(config, "head")
        assert conn.scalar(text("SELECT count(*) FROM example_set_member")) == 1
        conn.execute(text("UPDATE legal_hold SET expires_on = CURRENT_DATE - 1"))
    finally:
        command.upgrade(config, "head")
        db_session.expire_all()

    for table in ("example", "example_set_member", "example_set_version"):
        assert conn.scalar(text("SELECT to_regclass(:name)"), {"name": table}) is None
    assert db_session.get_one(AnnotationConfirmation, confirmation["id"]).active
    original = db_session.get_one(EffectiveConfig, legacy_id)
    assert original.snapshot == data and original.content_hash == digest
    status = api.get("/api/configs").json()
    assert status["active"]["id"] == legacy_id and status["candidate"] is None
    assert_supported(status["active"]["snapshot"])
