import os
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import create_db_engine, get_session
from app.main import create_app
from tests.db_utils import ensure_database, migrate, resolve_test_database_url


@pytest.fixture(scope="session")
def database_url() -> str:
    url = resolve_test_database_url()
    try:
        ensure_database(url)
    except OperationalError as exc:
        # Locally, database tests are skipped without Postgres; in CI they must run.
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Postgres is not reachable; run `docker compose up -d postgres` ({exc})")
    return url


@pytest.fixture(scope="session")
def db_engine(database_url: str) -> Iterator[Engine]:
    engine = create_db_engine(database_url)
    migrate(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    """Session whose changes, including commits, are rolled back after the test."""
    with db_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings(_env_file=None, database_url=resolve_test_database_url()))


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def api(app: FastAPI, db_session: Session) -> Iterator[TestClient]:
    """A client whose requests use the test connection, so their commits are rolled back."""

    def session() -> Iterator[Session]:
        with Session(
            bind=db_session.connection(),
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        ) as s:
            yield s

    app.dependency_overrides[get_session] = session
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()
