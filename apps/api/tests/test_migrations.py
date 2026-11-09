from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from app.models import Base
from tests.db_utils import alembic_config, migrate


def has_vector_extension(engine: Engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar()
        )


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def head_revision(engine: Engine) -> str:
    with engine.connect() as connection:
        heads = ScriptDirectory.from_config(alembic_config(connection)).get_heads()
    assert len(heads) == 1, f"expected a single migration head, got {heads}"
    return heads[0]


def test_upgrade_reaches_head_with_vector_extension(db_engine: Engine) -> None:
    assert current_revision(db_engine) == head_revision(db_engine)
    assert has_vector_extension(db_engine)


def test_downgrade_to_base_and_upgrade_again(db_engine: Engine) -> None:
    try:
        with db_engine.begin() as connection:
            command.downgrade(alembic_config(connection), "base")

        assert current_revision(db_engine) is None
        assert not has_vector_extension(db_engine)
        with db_engine.connect() as connection:
            leftover = connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
                )
            ).all()
        assert leftover == []
    finally:
        migrate(db_engine)

    assert current_revision(db_engine) == head_revision(db_engine)
    assert has_vector_extension(db_engine)


def test_models_match_migrations(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)

    assert diff == []
