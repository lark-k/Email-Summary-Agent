import io
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.cli import EXIT_ERROR, EXIT_OK, EXIT_PARTIAL, main
from app.core.config import Settings
from app.models import Classification, MailGroup, Message, MessageGroup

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
            "clean",
            "classify",
            "priority",
        ]
        assert re.fullmatch(
            r"ingest: 42 in \d+ ms \(stored 39, duplicates 1, loops dropped 2, "
            r"unknown group 1, failed 0\)",
            lines[0],
        )
        assert lines[4].startswith("classify: 28 in ")
        assert "classified 28," in lines[4]
        assert count(db_session, Classification) == 28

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


def test_database_unavailable(capsys: pytest.CaptureFixture[str]) -> None:
    settings = Settings(_env_file=None, database_url="postgresql+psycopg://u:p@127.0.0.1:1/none")

    code = main(["groups", "list"], settings=settings, out=io.StringIO())

    assert code == EXIT_ERROR
    assert "database unavailable" in capsys.readouterr().err
