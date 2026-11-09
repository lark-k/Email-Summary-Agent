from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.db import create_session_factory, get_session, session_scope


@pytest.fixture
def scratch_table(db_engine: Engine) -> Iterator[str]:
    with db_engine.begin() as connection:
        connection.execute(text("CREATE TABLE _session_scope_check (value int)"))
    yield "_session_scope_check"
    with db_engine.begin() as connection:
        connection.execute(text("DROP TABLE _session_scope_check"))


def count_rows(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def test_session_scope_commits_on_success(db_engine: Engine, scratch_table: str) -> None:
    factory = create_session_factory(db_engine)

    with session_scope(factory) as session:
        session.execute(text(f"INSERT INTO {scratch_table} VALUES (1)"))

    assert count_rows(db_engine, scratch_table) == 1


def test_session_scope_rolls_back_on_error(db_engine: Engine, scratch_table: str) -> None:
    factory = create_session_factory(db_engine)

    with pytest.raises(RuntimeError), session_scope(factory) as session:
        session.execute(text(f"INSERT INTO {scratch_table} VALUES (1)"))
        raise RuntimeError("abort")

    assert count_rows(db_engine, scratch_table) == 0


def test_get_session_dependency_yields_working_session(app: FastAPI, db_engine: Engine) -> None:
    @app.get("/_test/db")
    def read(session: Annotated[Session, Depends(get_session)]) -> dict[str, int]:
        return {"value": session.execute(text("SELECT 41 + 1")).scalar_one()}

    response = TestClient(app).get("/_test/db")

    assert response.json() == {"value": 42}
