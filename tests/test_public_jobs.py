"""Check open client routes and approval settings."""

import asyncio
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import anyio.to_thread
import httpx
import pytest

from khoai_logic_api.api import jobs
from khoai_logic_api.clients.runner_client import RunnerClient
from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob
from khoai_logic_api.db.session import get_session
from khoai_logic_api.main import create_app
from khoai_logic_api.schemas.jobs import VerifyRequest
from khoai_logic_api.services import job_service

JOB_ID = UUID("12345678-1234-5678-1234-567812345678")
NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


class MemorySession:
    """Supply one persisted job without a PostgreSQL connection."""

    def __init__(self) -> None:
        self.job = VerificationJob(id=JOB_ID, claim="A claim", mode="logic_only", source_urls=[],
                                   is_public=False, status="queued", created_at=NOW, updated_at=NOW)
        self.commits = 0
        self.dispatches: list[UUID] = []

    def add(self, job: VerificationJob) -> None:
        job.id = JOB_ID
        job.created_at = NOW
        job.updated_at = NOW
        self.job = job

    def commit(self) -> None:
        self.commits += 1

    def refresh(self, _job: VerificationJob) -> None:
        pass

    def scalars(self, _statement: object) -> list[VerificationJob]:
        return [self.job]

    def get(self, _model: object, job_id: UUID, with_for_update: bool = False) -> VerificationJob | None:
        return self.job if job_id == JOB_ID else None


@pytest.fixture
def app_and_session(monkeypatch: pytest.MonkeyPatch):
    """Keep both configured keys while making requests without headers."""

    monkeypatch.setenv("CLIENT_API_KEY", "unused-client-key")
    monkeypatch.setenv("RUNNER_API_KEY", "runner-key")
    monkeypatch.delenv("REQUIRE_RUNNER_APPROVAL", raising=False)
    get_settings.cache_clear()
    session = MemorySession()
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    # Record scheduled work without making a runner HTTP request.
    monkeypatch.setattr(jobs, "dispatch_job", lambda job_id: session.dispatches.append(job_id))
    monkeypatch.setattr(jobs, "vote_summary", lambda _session, _job_id, _voter_id=None: (0, 0, None))

    # Run the synchronous handlers inline with this in-memory test session.
    async def run_inline(func, *args, **_kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_inline)
    yield app, session
    get_settings.cache_clear()


def send(app, method: str, path: str, body: dict | None = None,
         headers: dict[str, str] | None = None) -> httpx.Response:
    """Exercise an API route with no authorization or API key header."""

    async def request() -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.request(method, path, json=body, headers=headers)

    return asyncio.run(request())


@pytest.mark.parametrize("approval_value", [None, "true"])
def test_verify_is_open(app_and_session, monkeypatch: pytest.MonkeyPatch,
                        approval_value: str | None) -> None:
    app, session = app_and_session
    if approval_value is not None:
        monkeypatch.setenv("REQUIRE_RUNNER_APPROVAL", approval_value)
        get_settings.cache_clear()
    response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "mode": "logic_only"})
    assert response.status_code == 202
    assert response.json()["data"]["job_id"] == str(JOB_ID)
    assert response.json()["code"] == 202
    assert response.json()["status"] == "success"
    assert response.headers["Location"] == f"/api/v1/jobs/{JOB_ID}"
    assert session.commits == 1
    assert session.job.status == "queued"
    assert session.dispatches == []


def test_verify_auto_dispatches_when_approval_disabled(app_and_session, monkeypatch: pytest.MonkeyPatch) -> None:
    app, session = app_and_session
    monkeypatch.setenv("REQUIRE_RUNNER_APPROVAL", "false")
    get_settings.cache_clear()
    response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "mode": "logic_only"})
    assert response.status_code == 202
    assert session.commits == 1
    assert session.dispatches == [JOB_ID]


@pytest.mark.parametrize("email", [None, "", "person@example.com"])
def test_verify_persists_optional_email(app_and_session, email: str | None) -> None:
    app, session = app_and_session
    response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "email": email})
    assert response.status_code == 202
    assert session.job.email == email
    assert "email" not in response.json()["data"]


def test_verify_schedules_confirmation_only_after_commit(app_and_session, monkeypatch: pytest.MonkeyPatch) -> None:
    app, session = app_and_session
    calls = []
    monkeypatch.setattr(jobs, "notify_submission", lambda job_id, email, claim:
                        calls.append((session.commits, job_id, email, claim)))
    response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "email": "person@example.com"})
    assert response.status_code == 202
    assert calls == [(1, JOB_ID, "person@example.com", "A claim")]


def test_verify_skips_confirmation_for_invalid_email(app_and_session, monkeypatch: pytest.MonkeyPatch) -> None:
    app, _session = app_and_session
    with patch.object(jobs, "notify_submission") as notify:
        response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "email": "invalid-address"})
    assert response.status_code == 202
    notify.assert_not_called()


def test_verify_succeeds_when_submission_delivery_fails(app_and_session, monkeypatch: pytest.MonkeyPatch) -> None:
    app, session = app_and_session
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "sender@example.com")
    get_settings.cache_clear()
    with patch("khoai_logic_api.services.email_sender.smtplib.SMTP", side_effect=OSError("offline")):
        response = send(app, "POST", "/api/v1/verify", {"claim": "A claim", "email": "person@example.com"})
    assert response.status_code == 202
    assert session.commits == 1


def test_claim_route_is_removed(app_and_session) -> None:
    app, session = app_and_session
    response = send(app, "POST", "/api/v1/internal/jobs/claim", headers={"X-API-Key": "runner-key"})
    assert response.status_code == 404
    assert response.json() == {"code": 404, "status": "error", "messages": "Not Found", "data": None}
    assert session.job.status == "queued"
    assert session.dispatches == []


def test_auto_dispatch_uses_existing_runner_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Automatic dispatch sends the saved job to the runner."""

    session = MemorySession()
    sent: list[tuple[UUID, VerifyRequest]] = []

    class FakeRunnerClient:
        def __init__(self, _settings: object) -> None:
            pass

        def verify(self, job_id: UUID, request: VerifyRequest) -> int:
            sent.append((job_id, request))
            return 200

    monkeypatch.setattr(job_service, "new_session", lambda: nullcontext(session))
    monkeypatch.setattr(job_service, "RunnerClient", FakeRunnerClient)
    job_service.dispatch_job(JOB_ID)
    assert sent[0][0] == JOB_ID and sent[0][1].claim == "A claim"
    assert session.job.status == "running"
    assert session.commits == 1


def test_job_list_is_open(app_and_session) -> None:
    app, _session = app_and_session
    response = send(app, "GET", "/api/v1/jobs")
    assert response.status_code == 200
    assert {key: value for key, value in response.json().items() if key != "data"} == {
        "code": 200, "status": "success", "messages": "Request completed successfully."}
    assert response.json()["data"] == [{
        "id": str(JOB_ID), "text": "A claim", "created_at": NOW.isoformat().replace("+00:00", "Z"),
        "updated_at": NOW.isoformat().replace("+00:00", "Z"), "started_at": None, "completed_at": None,
        "status": "queued"}]


def test_job_list_forwards_filters_and_pagination(app_and_session, monkeypatch: pytest.MonkeyPatch) -> None:
    app, session = app_and_session
    received = []

    def capture(_session, limit, offset, status, text):
        received.append((limit, offset, status, text))
        return [session.job]

    monkeypatch.setattr(jobs, "list_jobs", capture)
    response = send(app, "GET", "/api/v1/jobs?limit=1&offset=2&status=queued&text=claim")
    assert response.status_code == 200
    assert received == [(1, 2, "queued", "claim")]
    parameters = app.openapi()["paths"]["/api/v1/jobs"]["get"]["parameters"]
    assert {item["name"] for item in parameters} == {"limit", "offset", "status", "text"}


def test_job_list_text_relevance_and_pagination() -> None:
    def make_job(number: int, claim: str, created_at: datetime) -> VerificationJob:
        return VerificationJob(id=UUID(int=number), claim=claim, status="queued",
                               created_at=created_at, updated_at=created_at)

    phrase = make_job(1, "Hà Nội is the capital", NOW)
    newer_phrase = make_job(2, "Travel to Ha Noi", NOW + timedelta(hours=1))
    tokens = make_job(3, "Hà and Nội are words", NOW + timedelta(hours=2))
    unmatched = make_job(4, "Other claim", NOW + timedelta(hours=3))
    da_nang = make_job(5, "Đà Nẵng is a city", NOW + timedelta(hours=4))

    class SearchSession:
        def scalars(self, _statement):
            return [unmatched, tokens, phrase, newer_phrase, da_nang]

    session = SearchSession()
    assert job_service.list_jobs(session, 10, 0, text="ha noi") == [newer_phrase, phrase, tokens]
    assert job_service.list_jobs(session, 1, 1, text="HÀ NỘI") == [phrase]
    assert job_service.list_jobs(session, 10, 0, text="other") == [unmatched]
    assert job_service.list_jobs(session, 10, 0, text="da nang") == [da_nang]
    assert job_service.list_jobs(session, 10, 0, text="not present") == []


def test_job_list_status_filters_database_query() -> None:
    session = MemorySession()
    statements = []

    def capture(statement):
        statements.append(statement)
        return [session.job]

    session.scalars = capture
    assert job_service.list_jobs(session, 20, 0, status="queued") == [session.job]
    assert "verification_jobs.status = :status_1" in str(statements[0])
    assert job_service.list_jobs(session, 20, 0, status="queued", text="claim") == [session.job]
    assert "verification_jobs.status = :status_1" in str(statements[1])


def test_job_detail_is_open(app_and_session) -> None:
    app, _session = app_and_session
    response = send(app, "GET", f"/api/v1/jobs/{JOB_ID}")
    assert response.status_code == 200
    assert response.json()["data"]["id"] == str(JOB_ID)
    assert response.json()["data"]["claim"] == "A claim"
    assert response.json()["data"]["definitions_and_criteria"] is None
    assert response.json()["data"]["comparison_cases"] is None


def test_job_detail_returns_one_canonical_report(app_and_session) -> None:
    app, session = app_and_session
    session.job.status = "completed"
    session.job.verdict = "complete"
    session.job.sub_claims = [{
            "id": "C1", "text": "A claim", "quote": "A claim", "lean_verdict": "PROVED",
            "axioms_used": [], "explanation": "Proof compiled.",
        }]
    session.job.evidence = {"C1": {
        "status": "skipped", "queries": {"supporting": "", "counter": "", "base_rate": ""},
        "candidates": [],
    }}
    session.job.lean_files = [{"path": "Proof.lean", "sha256": "abc", "content": "theorem C1 : True := by trivial"}]
    session.job.lean_report = "exit_code=0"
    session.job.summary = "Verified."
    session.job.overall_note = ""
    session.job.definitions_and_criteria = [{"term": "tyrant", "criteria": ["Abuse of power"],
                                             "sources": ["https://source.example/criteria"]}]
    session.job.comparison_cases = {"positive": [], "negative": []}
    session.job.result = {"job_id": str(JOB_ID), "status": "complete", "reason": None,
                          "verified_at": "2026-12-21T00:00:00Z"}
    data = send(app, "GET", f"/api/v1/jobs/{JOB_ID}").json()["data"]
    assert data["sub_claims"][0]["id"] == "C1" and "evidence" not in data["sub_claims"][0]
    assert data["evidence"]["C1"]["status"] == "skipped"
    assert data["lean_files"][0]["content"] == "theorem C1 : True := by trivial"
    assert data["summary"] == "Verified." and data["overall_note"] == ""
    assert data["definitions_and_criteria"] == session.job.definitions_and_criteria
    assert data["comparison_cases"] == session.job.comparison_cases
    assert set(data["result"]) == {"job_id", "status", "reason", "verified_at"}


def test_invalid_job_request_uses_error_envelope(app_and_session) -> None:
    app, _session = app_and_session
    response = send(app, "POST", "/api/v1/verify", {"claim": ""})
    assert response.status_code == 422
    assert response.json() == {"code": 422, "status": "error",
                               "messages": "Invalid request.", "data": None}
    schema = app.openapi()["paths"]["/api/v1/verify"]["post"]["responses"]
    assert schema["202"]["content"]["application/json"]["schema"]["properties"]["data"] == {
        "$ref": "#/components/schemas/VerifyResponse"}
    assert schema["422"]["content"]["application/json"]["schema"]["properties"]["data"] == {
        "type": "null"}


def test_runner_dispatch_still_sends_shared_key() -> None:
    """The open client routes do not weaken outgoing runner authentication."""

    captured: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200)

    original_client = httpx.Client
    settings = SimpleNamespace(runner_api_key="runner-key", runner_base_url="http://runner",
                               runner_timeout_seconds=10)
    with patch("khoai_logic_api.clients.runner_client.httpx.Client",
               side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs)):
        assert RunnerClient(settings).verify(JOB_ID, VerifyRequest(claim="A claim", mode="logic_only")) == 200
    assert captured[0].headers["Authorization"] == "Bearer runner-key"
    assert captured[0].headers["X-Callback-Required"] == "1"
