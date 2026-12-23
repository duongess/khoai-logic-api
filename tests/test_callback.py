"""Exercise callback authentication and terminal row updates without PostgreSQL."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import httpx
import pytest
import anyio.to_thread

from khoai_logic_api.api import auth
from khoai_logic_api.db.session import get_session
from khoai_logic_api.main import create_app

JOB_ID = UUID("12345678-1234-5678-1234-567812345678")
KEY = "test-runner-key"


class MemorySession:
    """Record the row mutations made by the callback service."""

    def __init__(self, job: SimpleNamespace | None) -> None:
        self.job = job
        self.commits = 0

    def get(self, _model: object, job_id: UUID, with_for_update: bool = False) -> SimpleNamespace | None:
        assert with_for_update
        return self.job if job_id == JOB_ID else None

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass


def payload() -> dict:
    """Build a typed result with the duplicate callback columns populated."""

    evidence = {"status": "skipped", "queries": {"supporting": "", "counter": "", "base_rate": ""}, "candidates": []}
    sub_claim = {"id": "C1", "text": "Is this true?", "lean_verdict": "PROVED", "axioms_used": [],
                 "evidence": evidence, "explanation": "Proof compiled."}
    lean_file = {"path": "Proof.lean", "sha256": "abc", "content": "theorem C1 : True := by trivial"}
    result = {"job_id": str(JOB_ID), "status": "complete", "reason": None, "sub_claims": [sub_claim],
              "lean_files": [lean_file], "lean_report": "exit_code=0", "summary": "Verified.",
              "overall_note": "", "verified_at": "2026-12-21T00:00:00Z"}
    return {"status": "completed", "verdict": "complete", "sub_claims": [sub_claim],
            "evidence": {"C1": evidence}, "lean_files": [lean_file], "result": result, "error": None}


def send(session: MemorySession, body: dict, key: str | None = KEY,
         endpoint: str = "callback") -> httpx.Response:
    """Call the real FastAPI route with one injected database session."""

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session

    async def request() -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = {"X-API-Key": key} if key is not None else {}
            return await client.post(f"/api/v1/internal/jobs/{JOB_ID}/{endpoint}", json=body, headers=headers)

    return asyncio.run(request())


@pytest.fixture(autouse=True)
def runner_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set callback auth independently of local environment files."""

    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(runner_api_key=KEY))
    # Run synchronous FastAPI handlers inline; this test uses an in-memory session.
    async def run_inline(func, *args, **_kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_inline)


def test_valid_key_updates_job() -> None:
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    job = SimpleNamespace(status="running", started_at=started, completed_at=None, updated_at=None)
    session = MemorySession(job)
    response = send(session, payload())
    assert response.status_code == 200
    assert response.json() == {"code": 200, "status": "success",
                               "messages": "Request completed successfully.", "data": {"status": "ok"}}
    assert session.commits == 1
    assert job.status == "completed" and job.verdict == "complete"
    assert job.sub_claims[0]["id"] == "C1" and "evidence" not in job.sub_claims[0]
    assert job.evidence["C1"]["status"] == "skipped"
    assert job.lean_files[0]["content"] == "theorem C1 : True := by trivial"
    assert job.lean_report == "exit_code=0" and job.summary == "Verified."
    assert job.overall_note == ""
    assert not any(field in job.result for field in
                   ("sub_claims", "evidence", "lean_files", "lean_report", "summary", "overall_note"))
    assert job.completed_at == job.updated_at
    assert job.started_at == started
    assert job.completed_at <= datetime.now(timezone.utc)


def test_callback_saves_level_two_fields_once_at_top_level() -> None:
    body = payload()
    definitions = [{"term": "tyrant", "criteria": ["Absolute power"],
                    "sources": ["https://source.example/definition"]}]
    comparisons = {"positive": [{"entity": "A", "reason": "Met the criteria",
                                 "url": "https://source.example/a"}],
                   "negative": [{"entity": "B", "reason": "Did not meet the criteria",
                                 "url": "https://source.example/b"}]}
    body["result"]["definitions_and_criteria"] = definitions
    body["result"]["comparison_cases"] = comparisons
    body["definitions_and_criteria"] = definitions
    body["comparison_cases"] = comparisons
    job = SimpleNamespace(status="running", started_at=None, completed_at=None, updated_at=None)
    assert send(MemorySession(job), body).status_code == 200
    assert job.definitions_and_criteria == definitions
    assert job.comparison_cases == comparisons
    assert "definitions_and_criteria" not in job.result
    assert "comparison_cases" not in job.result


def test_callback_rejects_mismatched_level_two_fields() -> None:
    body = payload()
    body["result"]["definitions_and_criteria"] = [{"term": "tyrant", "criteria": ["A"], "sources": []}]
    body["definitions_and_criteria"] = [{"term": "tyrant", "criteria": ["B"], "sources": []}]
    session = MemorySession(SimpleNamespace(status="running", completed_at=None, updated_at=None))
    assert send(session, body).status_code == 422
    assert session.commits == 0


def test_callback_accepts_quote_and_skipped_lean_verdict() -> None:
    job = SimpleNamespace(status="running", started_at=None, completed_at=None, updated_at=None)
    body = payload()
    body["sub_claims"][0]["quote"] = body["sub_claims"][0]["text"]
    body["sub_claims"][0]["lean_verdict"] = "SKIPPED"
    body["result"]["sub_claims"] = body["sub_claims"]
    response = send(MemorySession(job), body)
    assert response.status_code == 200
    assert job.sub_claims[0]["quote"] == "Is this true?"
    assert job.sub_claims[0]["lean_verdict"] == "SKIPPED"


@pytest.mark.parametrize("key", [None, "wrong-key"])
def test_invalid_key_is_rejected(key: str | None, caplog) -> None:
    session = MemorySession(SimpleNamespace(status="running"))
    response = send(session, payload(), key)
    assert response.status_code == 401
    assert response.json() == {"code": 401, "status": "error", "messages": "Unauthorized", "data": None}
    assert session.commits == 0
    assert "internal authorization failed" in caplog.text
    assert KEY not in caplog.text


def test_unknown_job_returns_404(caplog) -> None:
    assert send(MemorySession(None), payload()).status_code == 404
    assert "callback job ID not found" in caplog.text


@pytest.mark.parametrize("status", ["completed", "failed", "rejected"])
def test_callback_replaces_terminal_data_without_replacing_first_timestamps(status: str) -> None:
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    started = datetime(2025, 12, 31, tzinfo=timezone.utc)
    job = SimpleNamespace(status=status, verdict="partial", result={"saved": True},
                          error="old error", started_at=started, completed_at=first,
                          updated_at=first)
    session = MemorySession(job)
    assert send(session, payload()).status_code == 200
    assert session.commits == 1
    assert job.status == "completed" and job.verdict == "complete"
    assert job.summary == "Verified." and job.error is None
    assert job.started_at == started and job.completed_at == first
    assert job.updated_at > first


def test_mismatched_result_id_returns_422() -> None:
    body = payload()
    body["result"]["job_id"] = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    session = MemorySession(SimpleNamespace(status="running"))
    response = send(session, body)
    assert response.status_code == 422
    assert response.json() == {"code": 422, "status": "error",
                               "messages": "Result job ID does not match path", "data": None}
    assert session.commits == 0


def test_failed_callback_stores_safe_error() -> None:
    job = SimpleNamespace(status="running", completed_at=None, updated_at=None)
    body = {"status": "failed", "error": "Runner verification failed"}
    assert send(MemorySession(job), body).status_code == 200
    assert job.status == "failed" and job.result is None
    assert job.error == "Runner verification failed"


def test_failed_replay_clears_previous_result() -> None:
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    job = SimpleNamespace(status="completed", verdict="complete",
                          result={"saved": True}, error=None, started_at=first,
                          completed_at=first, updated_at=first)
    session = MemorySession(job)
    assert send(session, {"status": "failed", "error": "Replay failed"}).status_code == 200
    assert session.commits == 1 and job.status == "failed"
    assert all(getattr(job, field) is None for field in
               ("verdict", "sub_claims", "evidence", "lean_files", "lean_report",
                "summary", "overall_note", "result"))
    assert job.error == "Replay failed"
    assert job.started_at == job.completed_at == first and job.updated_at > first


def test_queued_job_accepts_manual_runner_callback() -> None:
    job = SimpleNamespace(status="queued", started_at=None, completed_at=None, updated_at=None)
    session = MemorySession(job)
    assert send(session, payload()).status_code == 200
    assert job.status == "completed"
    assert job.completed_at is not None
    assert job.started_at is None


def test_start_records_manual_runner_time_once() -> None:
    job = SimpleNamespace(status="queued", started_at=None, completed_at=None, updated_at=None)
    session = MemorySession(job)
    response = send(session, {}, endpoint="start")
    assert response.json() == {"code": 200, "status": "success",
                               "messages": "Request completed successfully.", "data": {"status": "running"}}
    started = job.started_at
    assert started is not None and job.updated_at == started
    assert job.status == "running" and session.commits == 1
    assert send(session, {}, endpoint="start").status_code == 200
    assert job.started_at == started and session.commits == 1
    assert send(session, payload()).status_code == 200
    assert job.started_at == started and job.completed_at >= started


def test_start_requires_key_and_marks_terminal_job_running_for_replay() -> None:
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    completed = datetime(2026, 1, 2, tzinfo=timezone.utc)
    job = SimpleNamespace(status="completed", started_at=started, completed_at=completed, updated_at=completed)
    session = MemorySession(job)
    assert send(session, {}, key="wrong", endpoint="start").status_code == 401
    assert send(session, {}, endpoint="start").status_code == 200
    assert send(MemorySession(None), {}, endpoint="start").status_code == 404
    assert job.status == "running" and job.started_at == started
    assert job.completed_at == completed and job.updated_at > completed
    assert session.commits == 1


def test_start_keeps_automatic_dispatch_time() -> None:
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    job = SimpleNamespace(status="running", started_at=started, updated_at=started)
    session = MemorySession(job)
    assert send(session, {}, endpoint="start").status_code == 200
    assert job.started_at == started and session.commits == 0


def test_callback_notifies_once_after_commit() -> None:
    job = SimpleNamespace(id=JOB_ID, email="person@example.com", status="queued",
                          completed_at=None, updated_at=None)
    session = MemorySession(job)
    with patch("khoai_logic_api.services.job_service.notify_job") as notify:
        assert send(session, payload()).status_code == 200
        assert send(session, payload()).status_code == 200
    assert session.commits == 2
    notify.assert_called_once_with(job)


def test_failed_callback_does_not_send_email() -> None:
    job = SimpleNamespace(id=JOB_ID, email="person@example.com", status="queued",
                          completed_at=None, updated_at=None)
    session = MemorySession(job)
    with patch("khoai_logic_api.services.job_service.notify_job") as notify:
        assert send(session, {"status": "failed", "error": "Runner verification failed"}).status_code == 200
    assert session.commits == 1
    assert job.status == "failed"
    notify.assert_not_called()


def test_reject_requires_key_and_saves_reason_once() -> None:
    job = SimpleNamespace(id=JOB_ID, email="person@example.com", status="queued",
                          completed_at=None, updated_at=None)
    session = MemorySession(job)
    assert send(session, {"reason": "Not approved"}, key="wrong", endpoint="reject").status_code == 401
    with patch("khoai_logic_api.services.job_service.notify_job") as notify:
        response = send(session, {"reason": "Not approved"}, endpoint="reject")
        assert send(session, {}, endpoint="reject").status_code == 200
    assert response.json() == {"code": 200, "status": "success",
                               "messages": "Request completed successfully.", "data": {"status": "rejected"}}
    assert session.commits == 1
    assert job.status == "rejected" and job.error == "Not approved"
    assert job.completed_at == job.updated_at
    notify.assert_called_once_with(job)
    assert send(session, payload()).status_code == 200
    assert job.status == "completed" and session.commits == 2
    assert job.error is None


def test_reject_preserves_completed_job() -> None:
    job = SimpleNamespace(status="completed", error=None)
    session = MemorySession(job)
    response = send(session, {"reason": "Too late"}, endpoint="reject")
    assert response.status_code == 409
    assert response.json()["data"] is None
    assert job.status == "completed" and session.commits == 0
