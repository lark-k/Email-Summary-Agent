import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.errors import AppError, ErrorCode, code_for_status


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    @app.get("/_test/app-error")
    def raise_app_error() -> None:
        raise AppError(ErrorCode.CONFLICT, 409, details=[{"field": "name", "code": "taken"}])

    @app.get("/_test/http-error")
    def raise_http_error() -> None:
        raise HTTPException(status_code=403, detail="Some English sentence")

    @app.get("/_test/items/{item_id}")
    def get_item(item_id: int, limit: int = 10) -> dict[str, int]:
        return {"item_id": item_id, "limit": limit}

    @app.get("/_test/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail")

    return app


def test_app_error_returns_code_and_details(client: TestClient) -> None:
    response = client.get("/_test/app-error")

    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "conflict", "details": [{"field": "name", "code": "taken"}]}
    }


def test_http_exception_detail_text_is_not_exposed(client: TestClient) -> None:
    response = client.get("/_test/http-error")

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "forbidden"}}


def test_unknown_route_returns_not_found(client: TestClient) -> None:
    response = client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found"}}


def test_wrong_method_returns_method_not_allowed(client: TestClient) -> None:
    response = client.post("/health")

    assert response.status_code == 405
    assert response.json() == {"error": {"code": "method_not_allowed"}}
    assert response.headers["Allow"] == "GET"


def test_validation_error_lists_fields_and_codes(client: TestClient) -> None:
    response = client.get("/_test/items/abc", params={"limit": "many"})

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "validation_failed",
            "details": [
                {"field": "path.item_id", "code": "int_parsing"},
                {"field": "query.limit", "code": "int_parsing"},
            ],
        }
    }


def test_unexpected_error_hides_internals(client: TestClient) -> None:
    response = client.get("/_test/crash", headers={"X-Request-ID": "crash-1"})

    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal_error"}}
    assert "secret" not in response.text
    assert response.headers["X-Request-ID"] == "crash-1"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, ErrorCode.BAD_REQUEST),
        (401, ErrorCode.UNAUTHORIZED),
        (418, ErrorCode.BAD_REQUEST),
        (429, ErrorCode.RATE_LIMITED),
        (502, ErrorCode.INTERNAL_ERROR),
    ],
)
def test_code_for_status(status: int, code: ErrorCode) -> None:
    assert code_for_status(status) is code
