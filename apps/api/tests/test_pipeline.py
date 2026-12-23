import json
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker
from structlog.testing import capture_logs

from app.connectors import FileSource
from app.core.config import Settings
from app.llm import ClassificationRequest, FakeLLM, LLMError, LLMResponse, TokenLimitExceeded
from app.models import Category, Classification, MailGroup, Message, MessageGroup, Thread
from app.models.enums import Priority
from app.pipeline.ingest import ingest_messages
from app.pipeline.priority import BoostRules
from app.pipeline.run import PipelineConfig, PipelineReport, run_pipeline
from tests.llm_samples import SYNTHETIC_DIR

MANIFEST: dict[str, Any] = json.loads((SYNTHETIC_DIR / "manifest.json").read_text("utf-8"))
SETTINGS = Settings(
    _env_file=None,
    company_domains=MANIFEST["config"]["company_domains"],
    digest_sender=MANIFEST["config"]["digest_sender"],
    **MANIFEST["config"]["filters"],
)
CONFIG = PipelineConfig.from_settings(SETTINGS)
STEPS = ["ingest", "threads", "filters", "customers", "clean", "classify", "priority"]
CLASSIFIED = sorted(k for k, t in MANIFEST["threads"].items() if t["category"])


class Flaky(FakeLLM):
    """FakeLLM that raises `error` for threads whose subject contains `marker`."""

    def __init__(self, marker: str, error: Exception) -> None:
        self.marker, self.error = marker, error
        self.subjects: list[str | None] = []

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        self.subjects.append(request.subject)
        if self.marker in (request.subject or ""):
            raise self.error
        return super().classify(request, errors=errors, decision=decision)


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    return synthetic_factory(db_session)


def synthetic_factory(db_session: Session) -> sessionmaker[Session]:
    """Registers the sample groups; sessions on the test connection are rolled back after."""
    for g in MANIFEST["config"]["groups"]:
        db_session.add(MailGroup(address=g["address"], list_id=g["list_id"], name=g["name"]))
    db_session.flush()
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def run(
    factory: sessionmaker[Session],
    client: FakeLLM | None = None,
    *,
    files: bool = True,
    config: PipelineConfig = CONFIG,
) -> PipelineReport:
    items = FileSource([SYNTHETIC_DIR]).fetch() if files else ()
    return run_pipeline(factory, items, config=config, client=client or FakeLLM())


def source_ref(entry: dict[str, Any]) -> str:
    ref = (SYNTHETIC_DIR / entry["file"]).as_posix()
    return f"{ref}#{entry['index']}" if "index" in entry else ref


def stored_messages(session: Session) -> list[Message]:
    return list(
        session.scalars(
            select(Message).options(
                selectinload(Message.exclusion),
                selectinload(Message.group_links).selectinload(MessageGroup.mail_group),
            )
        )
    )


def thread_keys(session: Session) -> dict[str, int]:
    """Manifest thread key -> stored thread id, from the first message of each key."""
    by_ref = {m.source_ref: m for m in stored_messages(session)}
    keys: dict[str, int] = {}
    for entry in MANIFEST["messages"]:
        message = by_ref.get(source_ref(entry))
        if message is not None and message.thread_id is not None:
            keys.setdefault(entry["thread"], message.thread_id)
    return keys


def classification(session: Session, key: str) -> Classification | None:
    thread_id = thread_keys(session)[key]
    return session.scalar(select(Classification).where(Classification.thread_id == thread_id))


class TestSyntheticSamples:
    def test_results_match_the_manifest(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        report = run(factory)

        assert report.complete
        messages = stored_messages(db_session)
        by_ref = {m.source_ref: m for m in messages}
        by_message_id = {m.rfc_message_id: m for m in messages if m.rfc_message_id}
        members: dict[str, set[int]] = defaultdict(set)
        for entry in MANIFEST["messages"]:
            name = entry["file"] + (f"#{entry['index']}" if "index" in entry else "")
            if entry["filter"] == "loop":
                assert source_ref(entry) not in by_ref, name
                continue
            if "duplicate_of" in entry:
                message = by_message_id[entry["message_id"]]
                assert source_ref(entry) not in by_ref, name
            else:
                message = by_ref[source_ref(entry)]
            assert message.rfc_message_id == entry["message_id"], name
            assert message.sender_kind == entry["sender_kind"], name

            links = {link.mail_group.address: link.matched_by for link in message.group_links}
            for group in entry["groups"]:
                assert links.get(group) == entry["group_match"], name
            if not entry["groups"]:
                assert links == {}, name

            if entry["filter"] == "keep":
                assert message.exclusion is None, name
                assert message.cleaned_body is not None, name
            else:
                assert message.exclusion is not None, name
                assert (message.exclusion.kind, message.exclusion.rule) == (
                    entry["filter"],
                    entry["filter_rule"],
                ), name
                assert message.cleaned_body is None, name
            assert message.thread_id is not None, name
            members[entry["thread"]].add(message.thread_id)

        assert all(len(ids) == 1 for ids in members.values()), members
        thread_ids = {key: ids.pop() for key, ids in members.items()}
        assert len(set(thread_ids.values())) == len(thread_ids) == len(MANIFEST["threads"])
        assert len(messages) == sum(
            1 for e in MANIFEST["messages"] if e["filter"] != "loop" and "duplicate_of" not in e
        )

        categories = {i: code for i, code in db_session.execute(select(Category.id, Category.code))}
        for key, expected in MANIFEST["threads"].items():
            thread = db_session.get_one(Thread, thread_ids[key])
            groups = {
                link.mail_group.address
                for m in messages
                if m.thread_id == thread.id
                for link in m.group_links
            }
            assert thread.status == expected["status"], key
            assert groups == set(expected["groups"]), key
            row = db_session.scalar(
                select(Classification).where(Classification.thread_id == thread.id)
            )
            if expected["category"] is None:
                assert row is None, key
                continue
            assert row is not None, key
            assert row.category_id is not None
            assert categories[row.category_id] == expected["category"], key
            assert row.priority is Priority.MEDIUM, key

    def test_step_counts(self, factory: sessionmaker[Session]) -> None:
        with capture_logs() as logs:
            report = run(factory)

        steps = {s.name: s for s in report.steps}
        assert list(steps) == STEPS
        assert steps["ingest"].counts == {
            "stored": 39,
            "duplicates": 1,
            "loops_dropped": 2,
            "unknown_group": 1,
            "failed": 0,
        }
        assert steps["threads"].processed == 39
        assert steps["threads"].counts["created"] == len(MANIFEST["threads"])
        assert steps["filters"].counts == {
            "marketing": 4,
            "system_notifications": 4,
            "allowed": 1,
        }
        assert steps["clean"].processed == 31
        assert steps["classify"].processed == len(CLASSIFIED)
        assert steps["classify"].counts["classified"] == len(CLASSIFIED)
        assert steps["classify"].counts["tokens"] > 0
        assert steps["priority"].counts["changed"] == len(CLASSIFIED)
        assert all(s.duration_ms >= 0 for s in report.steps)

        logged = [e for e in logs if e["event"] == "pipeline_step"]
        assert [e["step"] for e in logged] == STEPS
        assert all("duration_ms" in e and "processed" in e for e in logged)
        assert logs[-1]["event"] == "pipeline_finished"
        assert logs[-1]["complete"] is True

    def test_a_second_run_changes_nothing(self, factory: sessionmaker[Session]) -> None:
        run(factory)
        client = Flaky("", RuntimeError())

        report = run(factory, client)

        assert report.complete
        steps = {s.name: s for s in report.steps}
        assert steps["ingest"].counts["stored"] == 0
        assert steps["ingest"].counts["duplicates"] == 40
        assert [steps[n].processed for n in STEPS[1:]] == [0, 0, 0, 0, 0, 0]
        assert client.subjects == []

    def test_mail_stored_by_an_earlier_import_is_processed(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        with factory.begin() as session:
            ingest_messages(
                session, FileSource([SYNTHETIC_DIR]).fetch(), digest_sender=SETTINGS.digest_sender
            )

        report = run(factory, files=False)

        steps = {s.name: s for s in report.steps}
        assert steps["ingest"].processed == 0
        assert steps["threads"].processed == 39
        assert steps["classify"].counts["classified"] == len(CLASSIFIED)
        assert db_session.scalars(select(Message).where(Message.thread_id.is_(None))).all() == []


class TestFailures:
    def test_a_failing_thread_does_not_stop_the_others(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        with capture_logs() as logs:
            report = run(factory, Flaky("Apple Silicon", RuntimeError("secret mail text")))

        assert not report.complete
        assert (report.classification.failed, report.failed_threads) == (1, [])
        assert report.classification.license_classified == len(CLASSIFIED)
        assert report.classification.classified == len(CLASSIFIED) - 1
        assert classification(db_session, "inquiry_1") is None
        assert classification(db_session, "inquiry_2") is not None
        failed = [e for e in logs if e["event"] == "platform_failed"]
        assert len(failed) == 1 and failed[0]["error"] == "RuntimeError"
        assert "secret mail text" not in str(logs)

        retry = run(factory, files=False)

        assert retry.complete
        assert retry.classification.classified == 1
        row = classification(db_session, "inquiry_1")
        assert row is not None and row.priority is Priority.MEDIUM

    def test_service_errors_are_retried_on_the_next_run(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        report = run(factory, Flaky("Apple Silicon", LLMError("timeout")))

        assert not report.complete
        assert (report.classification.failed, report.failed_threads) == (1, [])

        assert run(factory, files=False).classification.classified == 1
        assert classification(db_session, "inquiry_1") is not None

    def test_budget_exhaustion_leaves_the_rest_for_later(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        report = run(factory, Flaky("", TokenLimitExceeded("daily token limit")))

        assert not report.complete
        assert report.classification.budget_exhausted
        assert report.classification.checked == len(CLASSIFIED)
        assert report.classification.license_classified == len(CLASSIFIED)
        rows = db_session.scalars(select(Classification)).all()
        assert len(rows) == len(CLASSIFIED)
        assert all(
            r.classified_message_id is None and r.platform_result["summary_pending_for"]
            for r in rows
        )

        retry = run(factory, files=False)

        assert retry.complete
        assert retry.classification.classified == len(CLASSIFIED)


class TestPriority:
    def test_boost_rules_apply(self, factory: sessionmaker[Session], db_session: Session) -> None:
        config = PipelineConfig.from_settings(
            SETTINGS.model_copy(
                update={
                    "priority_boost_enabled": True,
                    "priority_boost_domains": ["northwind.example"],
                }
            )
        )
        assert config.boost == BoostRules(enabled=True, domains=frozenset({"northwind.example"}))

        run(factory, config=config)

        row = classification(db_session, "inquiry_1")
        assert row is not None and row.priority is Priority.HIGH
        other = classification(db_session, "demo_1")
        assert other is not None and other.priority is Priority.MEDIUM

    def test_results_without_priority_get_one(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run(factory)
        row = classification(db_session, "demo_1")
        assert row is not None
        row.priority = None
        db_session.flush()

        report = run(factory, files=False)

        assert report.priority.changed == 1
        db_session.refresh(row)
        assert row.priority is Priority.MEDIUM
