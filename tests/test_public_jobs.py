"""Check open client routes and approval settings."""

import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone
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
    assert response.json()["data"][0]["id"] == str(JOB_ID)


def test_job_detail_is_open(app_and_session) -> None:
    app, _session = app_and_session
    response = send(app, "GET", f"/api/v1/jobs/{JOB_ID}")
    assert response.status_code == 200
    assert response.json()["data"]["id"] == str(JOB_ID)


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
