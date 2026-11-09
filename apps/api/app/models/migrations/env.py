from alembic import context
from sqlalchemy import Connection, pool

from app.core.config import get_settings
from app.core.db import create_db_engine
from app.core.logging import configure_logging
from app.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Callers such as tests pass their own connection and keep their logging setup.
    connection = config.attributes.get("connection")
    if connection is not None:
        run_migrations(connection)
        return

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    engine = create_db_engine(settings.database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        run_migrations(connection)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
