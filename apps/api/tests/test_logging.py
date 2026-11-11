import json
import logging

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.logging import configure_logging


def json_lines(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_json_format_emits_one_object_per_line(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")

    structlog.get_logger("test").info("hello", count=3, note="中文")
    logging.getLogger("stdlib.test").warning("from stdlib")

    records = json_lines(capsys.readouterr().out)
    assert records[0]["event"] == "hello"
    assert records[0]["count"] == 3
    assert records[0]["note"] == "中文"
    assert records[0]["level"] == "info"
    assert records[0]["logger"] == "test"
    assert "timestamp" in records[0]
    assert records[1]["event"] == "from stdlib"
    assert records[1]["level"] == "warning"


def test_level_filters_lower_records(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING", "json")

    structlog.get_logger("test").info("dropped")
    structlog.get_logger("test").error("kept")

    assert [r["event"] for r in json_lines(capsys.readouterr().out)] == ["kept"]


def test_http_client_requests_are_not_logged(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")

    logging.getLogger("httpx2").info("HTTP Request: POST https://api.example/chat/completions")
    logging.getLogger("httpx2").warning("kept")

    assert [r["event"] for r in json_lines(capsys.readouterr().out)] == ["kept"]


def test_exception_is_rendered_into_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")

    try:
        raise ValueError("boom")
    except ValueError:
        structlog.get_logger("test").exception("failed")

    (record,) = json_lines(capsys.readouterr().out)
    assert "ValueError: boom" in str(record["exception"])


def test_request_is_logged_with_request_id(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    @app.get("/_test/ping")
    def ping() -> dict[str, bool]:
        return {"pong": True}

    configure_logging("INFO", "json")
    client = TestClient(app)

    client.get("/_test/ping", params={"token": "x"}, headers={"X-Request-ID": "req-42"})

    (record,) = [r for r in json_lines(capsys.readouterr().out) if r["event"] == "request"]
    assert record["request_id"] == "req-42"
    assert record["method"] == "GET"
    assert record["path"] == "/_test/ping"
    assert record["status"] == 200
    assert isinstance(record["duration_ms"], float)


def test_unhandled_error_is_logged_with_request_id(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    @app.get("/_test/crash")
    def crash() -> None:
        raise RuntimeError("boom")

    configure_logging("INFO", "json")
    client = TestClient(app, raise_server_exceptions=False)

    client.get("/_test/crash", headers={"X-Request-ID": "req-500"})

    records = json_lines(capsys.readouterr().out)
    request_log = next(r for r in records if r["event"] == "request")
    error_log = next(r for r in records if r["event"] == "unhandled_error")
    assert request_log["status"] == 500
    assert request_log["request_id"] == "req-500"
    assert error_log["request_id"] == "req-500"
    assert "RuntimeError: boom" in str(error_log["exception"])
