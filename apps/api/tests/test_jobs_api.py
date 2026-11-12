from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import JobRun
from app.models.enums import JobStatus, UserRole
from tests.api_utils import sign_in

START = datetime(2026, 11, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def viewer(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.VIEWER)
    return api


@pytest.fixture
def history(db_session: Session) -> list[JobRun]:
    """sync ok, classify failed, sync running, send ok; one minute apart."""
    runs = [
        JobRun(
            job_name="sync",
            status=JobStatus.SUCCEEDED,
            started_at=START,
            finished_at=START + timedelta(seconds=2),
            processed_count=3,
            details={"duration_ms": 2000, "steps": {"ingest": {"stored": 3}}},
        ),
        JobRun(
            job_name="classify",
            status=JobStatus.FAILED,
            started_at=START + timedelta(minutes=1),
            finished_at=START + timedelta(minutes=1, seconds=5),
            details={"duration_ms": 5000, "retryable": True},
            error_code="classification_failed",
            error_detail="1 threads failed",
        ),
        JobRun(job_name="sync", started_at=START + timedelta(minutes=2)),
        JobRun(
            job_name="send",
            status=JobStatus.SUCCEEDED,
            attempt=2,
            started_at=START + timedelta(minutes=3),
            finished_at=START + timedelta(minutes=3),
        ),
    ]
    db_session.add_all(runs)
    db_session.flush()
    return runs


def names(api: TestClient, **params: object) -> list[str]:
    response = api.get("/api/jobs", params=params)
    assert response.status_code == 200, response.text
    return [r["job_name"] for r in response.json()["items"]]


@pytest.mark.usefixtures("history")
class TestJobs:
    def test_newest_first(self, viewer: TestClient, history: list[JobRun]) -> None:
        body = viewer.get("/api/jobs").json()

        assert [r["id"] for r in body["items"]] == [r.id for r in reversed(history)]
        assert body["total"] == 4
        classify = body["items"][2]
        assert classify == {
            "id": history[1].id,
            "job_name": "classify",
            "status": "failed",
            "attempt": 1,
            "started_at": "2026-11-12T00:01:00Z",
            "finished_at": "2026-11-12T00:01:05Z",
            "processed_count": 0,
            "details": {"duration_ms": 5000, "retryable": True},
            "error_code": "classification_failed",
            "error_detail": "1 threads failed",
        }
        assert body["items"][1]["status"] == "running"
        assert body["items"][1]["finished_at"] is None

    def test_filters(self, viewer: TestClient) -> None:
        assert names(viewer, job_name="sync") == ["sync", "sync"]
        assert names(viewer, job_name=["send", "classify"]) == ["send", "classify"]
        assert names(viewer, status="failed") == ["classify"]
        assert names(viewer, job_name="sync", status="running") == ["sync"]
        assert names(viewer, job_name="daily_digest") == []

    def test_pages(self, viewer: TestClient) -> None:
        body = viewer.get("/api/jobs", params={"page": 2, "page_size": 3}).json()

        assert [r["job_name"] for r in body["items"]] == ["sync"]
        assert (body["total"], body["page"], body["page_size"]) == (4, 2, 3)

    def test_unknown_status(self, viewer: TestClient) -> None:
        response = viewer.get("/api/jobs", params={"status": "stuck"})

        assert response.status_code == 422
        assert response.json()["error"]["details"][0]["field"] == "query.status.0"


def test_requires_sign_in(api: TestClient) -> None:
    assert api.get("/api/jobs").status_code == 401
