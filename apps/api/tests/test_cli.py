import io
import json
import re
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.admin.auth import start_session
from app.cli import EXIT_ERROR, EXIT_OK, EXIT_PARTIAL, main
from app.core.config import Settings
from app.learning.configs import active_config, ensure_active
from app.llm import LLMError, LLMResponse, OpenAICompatClient, TokenUsage
from app.models import (
    AppUser,
    Classification,
    ConfigAudit,
    ConfigState,
    Digest,
    MailGroup,
    Message,
    MessageGroup,
    RecipientRule,
    UserSession,
)
from app.models.enums import DigestPeriod, UserRole

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
SETTINGS = Settings(_env_file=None)


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    """Sessions on the test connection, so CLI commits are rolled back after the test."""
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def run(
    factory: sessionmaker[Session], *argv: str, settings: Settings = SETTINGS
) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), settings=settings, session_factory=factory, out=out)
    return code, out.getvalue()


USER_SETTINGS = Settings(_env_file=None, company_domains=["example.com"])


def run_user(factory: sessionmaker[Session], *argv: str) -> tuple[int, str]:
    """User commands, with example.com configured as a company domain."""
    return run(factory, *argv, settings=USER_SETTINGS)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def register_synthetic_groups(factory: sessionmaker[Session]) -> None:
    manifest: dict[str, Any] = json.loads(
        (SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8")
    )
    for g in manifest["config"]["groups"]:
        assert run(factory, "groups", "add", g["address"], "--list-id", g["list_id"])[0] == 0


class TestGroups:
    def test_add_and_list(self, factory: sessionmaker[Session]) -> None:
        code, out = run(factory, "groups", "add", "Sales@Example.com", "--list-id", "<Sales.ex>")
        assert code == EXIT_OK
        assert out == "added sales@example.com (list-id sales.ex)\n"

        code, out = run(factory, "groups", "list")
        assert code == EXIT_OK
        assert out == "sales@example.com\tsales.ex\tsales\tenabled\n"

    def test_add_updates_existing_group(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run(factory, "groups", "add", "sales@example.com", "--name", "Sales")
        code, out = run(factory, "groups", "add", "sales@example.com", "--list-id", "sales.ex")

        assert code == EXIT_OK
        assert out.startswith("updated sales@example.com")
        group = db_session.scalars(select(MailGroup)).one()
        assert (group.list_id, group.name) == ("sales.ex", "Sales")


class TestUsers:
    def test_add_and_list(self, factory: sessionmaker[Session]) -> None:
        code, out = run_user(factory, "users", "add", " Ada@Example.com", "--role", "admin")
        assert (code, out) == (EXIT_OK, "added ada@example.com (admin, enabled)\n")
        code, out = run_user(factory, "users", "add", "bob@example.com", "--name", "Bob")
        assert out == "added bob@example.com (viewer, enabled)\n"

        code, out = run_user(factory, "users", "list")

        assert code == EXIT_OK
        assert out == (
            "ada@example.com\tadmin\ten\tenabled\t-\nbob@example.com\tviewer\ten\tenabled\tBob\n"
        )

    def test_add_updates_and_re_enables(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run_user(factory, "users", "add", "ada@example.com", "--name", "Ada")
        run_user(factory, "users", "disable", "ada@example.com")

        code, out = run_user(factory, "users", "add", "ada@example.com", "--role", "admin")

        assert (code, out) == (EXIT_OK, "updated ada@example.com (admin, enabled)\n")
        user = db_session.scalars(select(AppUser)).one()
        assert (user.name, user.role, user.enabled) == ("Ada", UserRole.ADMIN, True)

    def test_add_keeps_role_unless_given(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run_user(factory, "users", "add", "ada@example.com", "--role", "admin")
        run_user(factory, "users", "add", "ada@example.com", "--name", "Ada")

        assert db_session.scalars(select(AppUser)).one().role is UserRole.ADMIN

    def test_add_rejects_invalid_email(
        self,
        factory: sessionmaker[Session],
        db_session: Session,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert run_user(factory, "users", "add", "ada")[0] == EXIT_ERROR
        assert "error:" in capsys.readouterr().err
        assert count(db_session, AppUser) == 0

    def test_add_refuses_free_mail_and_other_domains(
        self,
        factory: sessionmaker[Session],
        db_session: Session,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert run_user(factory, "users", "add", "ada@gmail.com")[0] == EXIT_ERROR
        assert "user_free_mail" in capsys.readouterr().err
        assert run_user(factory, "users", "add", "ada@other.test")[0] == EXIT_ERROR
        assert "user_outside_company" in capsys.readouterr().err
        assert count(db_session, AppUser) == 0

    def test_disable_ends_sessions(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run_user(factory, "users", "add", "ada@example.com")
        user = db_session.scalars(select(AppUser)).one()
        with factory.begin() as session:
            start_session(
                session,
                session.get(AppUser, user.id),
                ttl=timedelta(hours=1),
                now=datetime.now(UTC),
            )

        code, out = run_user(factory, "users", "disable", "Ada@example.com")

        assert (code, out) == (EXIT_OK, "disabled ada@example.com, ended 1 sessions\n")
        assert count(db_session, UserSession) == 0
        db_session.refresh(user)
        assert user.enabled is False
        assert run_user(factory, "users", "list")[1].split("\t")[3] == "disabled"

    def test_disable_unknown_user(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert run_user(factory, "users", "disable", "nobody@example.com")[0] == EXIT_ERROR
        assert "no user nobody@example.com" in capsys.readouterr().err

    def test_last_admin_cannot_be_removed(
        self,
        factory: sessionmaker[Session],
        db_session: Session,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        run_user(factory, "users", "add", "ada@example.com", "--role", "admin")

        assert run_user(factory, "users", "disable", "ada@example.com")[0] == EXIT_ERROR
        assert "last_admin" in capsys.readouterr().err
        demoted = run_user(factory, "users", "add", "ada@example.com", "--role", "viewer")
        assert demoted[0] == EXIT_ERROR
        assert "last_admin" in capsys.readouterr().err
        db_session.expire_all()
        user = db_session.scalars(select(AppUser)).one()
        assert (user.role, user.enabled) == (UserRole.ADMIN, True)

    def test_role_must_be_known(self, factory: sessionmaker[Session]) -> None:
        with pytest.raises(SystemExit):
            run_user(factory, "users", "add", "ada@example.com", "--role", "owner")


class TestImport:
    def test_synthetic_samples(self, factory: sessionmaker[Session], db_session: Session) -> None:
        register_synthetic_groups(factory)

        code, out = run(factory, "import", str(SYNTHETIC_DIR))

        assert code == EXIT_OK
        assert out == ("stored 39, duplicates 1, loops dropped 2, unknown group 1, failed 0\n")
        assert count(db_session, Message) == 39

    def test_reimport_is_idempotent(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        register_synthetic_groups(factory)
        run(factory, "import", str(SYNTHETIC_DIR))
        before = (count(db_session, Message), count(db_session, MessageGroup))

        code, out = run(factory, "import", str(SYNTHETIC_DIR))

        assert code == EXIT_OK
        assert out.startswith("stored 0, duplicates 40, loops dropped 2,")
        assert (count(db_session, Message), count(db_session, MessageGroup)) == before

    def test_failures_are_listed_and_the_rest_is_committed(
        self, factory: sessionmaker[Session], db_session: Session, tmp_path: Path
    ) -> None:
        shutil.copy(SYNTHETIC_DIR / "customer" / "demo_1.eml", tmp_path / "a.eml")
        (tmp_path / "b.eml").write_bytes(b"Subject: no date\r\n\r\nBody\r\n")
        missing = tmp_path / "missing.mbox"

        code, out = run(factory, "import", str(tmp_path), str(missing))

        assert code == EXIT_PARTIAL
        lines = out.splitlines()
        assert lines[0] == "stored 1, duplicates 0, loops dropped 0, unknown group 1, failed 2"
        assert lines[1].startswith(f"failed {(tmp_path / 'b.eml').as_posix()}: parse_failed")
        assert lines[2].startswith(f"failed {missing.as_posix()}: read_failed")
        assert count(db_session, Message) == 1

    def test_requires_a_path(self, factory: sessionmaker[Session]) -> None:
        with pytest.raises(SystemExit) as exc:
            run(factory, "import")
        assert exc.value.code == EXIT_ERROR


class TestSummaryCheck:
    def test_upgrade_only_the_summary_provider_on_a_restored_database(self, factory, db_session):
        local = Settings(_env_file=None, classification_url="http://classifiers:8090")
        original = ensure_active(db_session, local)
        server = Settings(
            _env_file=None,
            llm_require_real=True,
            llm_api_key="server-key",
            company_domains=["changed.example"],
        )
        action = ("enable-real-summaries", "--from-config", str(original.id))
        assert run(factory, *action, settings=local)[0] == EXIT_ERROR
        assert (
            run(factory, *action, settings=server.model_copy(update={"llm_api_key": None}))[0]
            == EXIT_ERROR
        )
        state = db_session.get_one(ConfigState, 1)
        state.candidate_id = original.id
        db_session.flush()
        assert run(factory, *action, settings=server)[0] == EXIT_ERROR
        state.candidate_id = None
        db_session.flush()
        assert run(factory, *action, settings=server)[0] == EXIT_OK
        db_session.expire_all()
        updated = active_config(db_session)
        assert updated.id != original.id
        assert updated.snapshot["model"]["llm_provider"] == "openai"
        assert updated.snapshot["model"]["llm_model"] == "deepseek-flash"
        assert original.snapshot["model"]["llm_provider"] == "fake"
        assert updated.snapshot == {**original.snapshot, "model": updated.snapshot["model"]}
        assert "server-key" not in str(updated.snapshot)
        audit = db_session.scalars(select(ConfigAudit)).one()
        assert audit.from_config_id == original.id and audit.to_config_id == updated.id
        assert audit.reasons == ["real_summaries"]
        assert run(factory, *action, settings=server)[0] == EXIT_ERROR
        assert run(factory, "check-summary", settings=server)[0] == EXIT_OK

    def test_upgrade_refuses_a_keyword_classification_demo(self, factory, db_session):
        original = ensure_active(db_session, SETTINGS)
        server = Settings(_env_file=None, llm_require_real=True, llm_api_key="test")
        assert (
            run(
                factory, "enable-real-summaries", "--from-config", str(original.id), settings=server
            )[0]
            == EXIT_ERROR
        )
        assert active_config(db_session).id == original.id

    def test_no_request_or_initial_snapshot_by_default(self, factory, db_session, monkeypatch):
        def unexpected(*args, **kwargs):
            pytest.fail("Configuration check must not call the model")

        monkeypatch.setattr(OpenAICompatClient, "classify", unexpected)
        settings = Settings(_env_file=None, llm_api_key="test")
        code, output = run(factory, "check-summary", settings=settings)
        assert code == EXIT_OK and "model=deepseek-flash" in output
        assert active_config(db_session) is None
        assert run(factory, "check-summary", "--live")[0] == EXIT_ERROR
        current = ensure_active(db_session, SETTINGS)
        assert run(factory, "check-summary", "--live", settings=settings)[0] == EXIT_ERROR
        assert active_config(db_session) == current

    def test_live_only_checks_a_synthetic_summary(self, factory, db_session, monkeypatch):
        settings = Settings(_env_file=None, llm_api_key="test", llm_require_real=True)
        active = ensure_active(db_session, settings)
        calls = []

        def summarize(client, request, *, decision, errors):
            calls.append((client.model, request.messages[0].sender_address, decision))
            return LLMResponse(
                content=dict(
                    summary_zh="客户需要报价。",
                    summary_en="The buyer requests a quote.",
                    customer=None,
                    ask="pricing",
                    signals=[],
                ),
                model="deepseek-flash",
                usage=TokenUsage(prompt_tokens=21, completion_tokens=9),
            )

        monkeypatch.setattr(OpenAICompatClient, "classify", summarize)
        code, output = run(factory, "check-summary", "--live", settings=settings)
        assert code == EXIT_OK and "30 tokens" in output and f"config #{active.id}" in output
        assert calls == [("deepseek-flash", "buyer@example.test", "quote_new")]
        assert not count(db_session, Message) and not count(db_session, Classification)

        def unavailable(*args, **kwargs):
            raise LLMError("http_401")

        monkeypatch.setattr(OpenAICompatClient, "classify", unavailable)
        assert run(factory, "check-summary", "--live", settings=settings)[0] == EXIT_ERROR


class TestRun:
    def test_synthetic_samples(self, factory: sessionmaker[Session], db_session: Session) -> None:
        register_synthetic_groups(factory)
        manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
        settings = Settings(
            _env_file=None,
            company_domains=manifest["config"]["company_domains"],
            **manifest["config"]["filters"],
        )

        code, out = run(factory, "run", str(SYNTHETIC_DIR), settings=settings)

        assert code == EXIT_OK
        lines = out.splitlines()
        assert [line.partition(":")[0] for line in lines] == [
            "ingest",
            "threads",
            "filters",
            "customers",
            "clean",
            "classify",
            "priority",
        ]
        assert re.fullmatch(
            r"ingest: 42 in \d+ ms \(stored 39, duplicates 1, loops dropped 2, "
            r"unknown group 1, failed 0\)",
            lines[0],
        )
        assert lines[5].startswith("classify: 28 in ")
        assert "classified 28," in lines[5]
        assert count(db_session, Classification) == 28

    def test_run_keeps_the_configuration_used_to_create_the_client(
        self, factory: sessionmaker[Session], db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.learning.configs import ensure_active, save_snapshot
        from app.llm import FakeLLM
        from app.models import ConfigState

        original = ensure_active(db_session, SETTINGS)

        def switch_after_client_selection(settings, session_factory, *, effective_config):
            assert effective_config == original.snapshot
            next_snapshot = {**effective_config, "company_domains": ["changed.example"]}
            state = db_session.get_one(ConfigState, 1)
            state.active_id = save_snapshot(db_session, next_snapshot).id
            db_session.flush()
            return FakeLLM()

        monkeypatch.setattr("app.cli.create_llm_client", switch_after_client_selection)
        code, _ = run(factory, "run", str(SYNTHETIC_DIR / "customer" / "demo_1.eml"))
        assert code == EXIT_OK
        row = db_session.scalars(select(Classification)).one()
        assert (
            row.effective_config_id == original.id
            and row.effective_config_hash == original.content_hash
        )
        assert db_session.get_one(ConfigState, 1).active_id != original.id

    def test_without_paths_processes_pending_mail(
        self, factory: sessionmaker[Session], db_session: Session
    ) -> None:
        run(factory, "import", str(SYNTHETIC_DIR / "customer" / "demo_1.eml"))

        code, out = run(factory, "run")

        assert code == EXIT_OK
        assert out.startswith("ingest: 0 in ")
        assert count(db_session, Classification) == 1

    def test_failures_are_listed(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        (tmp_path / "b.eml").write_bytes(b"Subject: no date\r\n\r\nBody\r\n")

        code, out = run(factory, "run", str(tmp_path))

        assert code == EXIT_PARTIAL
        assert f"failed {(tmp_path / 'b.eml').as_posix()}: parse_failed" in out

    def test_real_model_needs_an_api_key(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        settings = Settings(_env_file=None, llm_provider="openai")

        assert run(factory, "run", settings=settings)[0] == EXIT_ERROR
        assert "LLM_API_KEY is required" in capsys.readouterr().err


class TestPreview:
    def test_writes_html_and_text(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        register_synthetic_groups(factory)
        run(factory, "run", str(SYNTHETIC_DIR / "customer" / "demo_1.eml"))
        with factory() as session:
            day = session.scalars(select(Message.internal_date)).one().date()
        settings = Settings(_env_file=None, timezone="UTC", console_base_url="https://c.test/")

        code, out = run(
            factory,
            "preview",
            "daily",
            "--date",
            day.isoformat(),
            "--language",
            "zh-CN",
            "--out",
            str(tmp_path),
            settings=settings,
        )

        assert code == EXIT_OK
        assert out.splitlines()[0] == f"subject: 每日邮件摘要 {day.isoformat()}：1 个会话"
        stem = tmp_path / f"daily-{day.isoformat()}-zh-CN"
        html = stem.with_suffix(".html").read_text(encoding="utf-8")
        text = stem.with_suffix(".txt").read_text(encoding="utf-8")
        assert html.startswith("<!DOCTYPE html>")
        assert "https://c.test/threads/" in html
        assert "会话数：1" in text

    def test_weekly_defaults_to_last_week(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        code, out = run(factory, "preview", "weekly", "--out", str(tmp_path))

        assert code == EXIT_OK
        (html,) = tmp_path.glob("weekly-*-en.html")
        week_start = date.fromisoformat(html.name.removeprefix("weekly-").removesuffix("-en.html"))
        assert week_start.weekday() == 0
        assert out.startswith(f"subject: Weekly email digest {week_start.isoformat()} to ")

    def test_weekly_needs_a_monday(
        self, factory: sessionmaker[Session], tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _ = run(factory, "preview", "weekly", "--date", "2026-11-04", "--out", str(tmp_path))

        assert code == EXIT_ERROR
        assert "a week starts on a Monday" in capsys.readouterr().err
        assert not list(tmp_path.iterdir())


class TestSend:
    def settings(self, outbox: Path, **fields: Any) -> Settings:
        return Settings(_env_file=None, timezone="UTC", outbox_dir=outbox, **fields)

    def add_rule(self, factory: sessionmaker[Session], **fields: Any) -> None:
        values: dict[str, Any] = {
            "name": "Everyone",
            "period": DigestPeriod.DAILY,
            "recipients": ["alice@example.com", "bob@example.com"],
        }
        with factory.begin() as session:
            session.add(RecipientRule(**(values | fields)))

    def test_finalizes_and_delivers_once(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        self.add_rule(factory)
        run(factory, "run", str(SYNTHETIC_DIR / "customer" / "demo_1.eml"))
        with factory() as session:
            day = session.scalars(select(Message.internal_date)).one().date()
        settings = self.settings(tmp_path)

        code, out = run(factory, "send", "daily", "--date", day.isoformat(), settings=settings)

        assert code == EXIT_OK
        assert re.fullmatch(
            rf"rule \d+ \(Everyone\), {day.isoformat()} revision 1: sent, 2/2 delivered\n", out
        )
        emls = sorted(p.name for p in tmp_path.glob("*.eml"))
        assert [name.partition("--")[2] for name in emls] == [
            "alice@example.com.eml",
            "bob@example.com.eml",
        ]
        before = {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()}

        code, again = run(factory, "send", "daily", "--date", day.isoformat(), settings=settings)

        assert (code, again) == (EXIT_OK, out)
        assert {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()} == before

    def test_skipped_empty_digest(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        self.add_rule(factory, skip_if_empty=True)

        code, out = run(
            factory, "send", "daily", "--date", "2026-11-02", settings=self.settings(tmp_path)
        )

        assert code == EXIT_OK
        assert out.endswith("2026-11-02 revision 1: sent, nothing to deliver\n")
        assert not tmp_path.exists() or not list(tmp_path.iterdir())

    def test_failed_deliveries_are_listed(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        self.add_rule(factory, recipients=["alice@example.com"])
        blocked = tmp_path / "outbox"
        blocked.write_text("", encoding="utf-8")

        code, out = run(
            factory, "send", "daily", "--date", "2026-11-02", settings=self.settings(blocked)
        )

        assert code == EXIT_PARTIAL
        assert "revision 1: finalized, 0/1 delivered" in out
        assert "  failed alice@example.com: outbox_write_failed (attempt 1)" in out

    def test_without_rules(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        code, out = run(
            factory, "send", "weekly", "--date", "2026-11-02", settings=self.settings(tmp_path)
        )

        assert (code, out) == (EXIT_OK, "no enabled weekly rules\n")

    def test_gmail_is_not_available_yet(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        settings = Settings(_env_file=None, email_sender="gmail")

        assert run(factory, "send", "daily", settings=settings)[0] == EXIT_ERROR
        assert "EMAIL_SENDER=gmail" in capsys.readouterr().err

    def test_weekly_needs_a_monday(
        self, factory: sessionmaker[Session], tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.add_rule(factory, period=DigestPeriod.WEEKLY)
        settings = self.settings(tmp_path)

        code, _ = run(factory, "send", "weekly", "--date", "2026-11-04", settings=settings)

        assert code == EXIT_ERROR
        assert "a week starts on a Monday" in capsys.readouterr().err
        with factory() as session:
            assert count(session, Digest) == 0


def test_database_unavailable(capsys: pytest.CaptureFixture[str]) -> None:
    settings = Settings(_env_file=None, database_url="postgresql+psycopg://u:p@127.0.0.1:1/none")

    code = main(["groups", "list"], settings=settings, out=io.StringIO())

    assert code == EXIT_ERROR
    assert "database unavailable" in capsys.readouterr().err
