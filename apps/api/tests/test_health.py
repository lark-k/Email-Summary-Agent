import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app import __version__
from app.core.config import Settings
from app.main import create_app


def test_server_requires_a_real_summary_service_before_start(
    db_engine: Engine, database_url: str
) -> None:
    settings = Settings(_env_file=None, database_url=database_url, llm_require_real=True)
    with pytest.raises(ValueError, match="LLM_API_KEY"), TestClient(create_app(settings)):
        pytest.fail("Expected a startup error before serving requests")
    real = Settings(
        _env_file=None, database_url=database_url, llm_api_key="test", llm_require_real=True
    )
    with TestClient(create_app(real)) as server:
        assert server.get("/health").status_code == 200


def test_health_reports_database_ok(client: TestClient, db_engine: Engine) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "database": "ok"}


def test_health_reports_database_unavailable() -> None:
    unreachable = "postgresql+psycopg://user:pass@127.0.0.1:1/missing"
    app = create_app(Settings(_env_file=None, database_url=unreachable))

    response = TestClient(app).get("/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "version": __version__,
        "database": "unavailable",
    }
    assert "pass" not in response.text


def test_response_carries_generated_request_id(client: TestClient) -> None:
    first = client.get("/health").headers["X-Request-ID"]
    second = client.get("/health").headers["X-Request-ID"]

    assert len(first) == 32
    assert first != second


def test_valid_incoming_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "abc-123.DEF_4"})

    assert response.headers["X-Request-ID"] == "abc-123.DEF_4"


def test_unsafe_incoming_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "bad id\twith spaces"})

    assert response.headers["X-Request-ID"] != "bad id\twith spaces"
    assert len(response.headers["X-Request-ID"]) == 32
