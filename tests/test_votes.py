"""Exercise anonymous vote routes and the PostgreSQL upsert path."""

from collections import Counter
from types import SimpleNamespace
from uuid import UUID

import anyio.to_thread
import pytest
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.sql.dml import Delete, Insert

from khoai_logic_api.config import get_settings
from khoai_logic_api.db.session import get_session
from khoai_logic_api.main import create_app
from tests.test_public_jobs import JOB_ID, MemorySession, send


class VoteSession(MemorySession):
    def __init__(self) -> None:
        super().__init__()
        self.votes: dict[tuple[UUID, str], tuple[str, str | None]] = {}

    def execute(self, statement):
        compiled = statement.compile(dialect=dialect())
        values = compiled.params
        if isinstance(statement, Insert):
            assert "ON CONFLICT ON CONSTRAINT job_votes_job_voter_key DO UPDATE" in str(compiled)
            self.votes[(values["job_id"], values["voter_id"])] = values["vote"], values["reason"]
        elif isinstance(statement, Delete):
            self.votes.pop((values["job_id_1"], values["voter_id_1"]), None)
        else:
            counts = Counter(vote for (job_id, _), (vote, _) in self.votes.items()
                             if job_id == values["job_id_1"])
            return SimpleNamespace(all=lambda: list(counts.items()))
        return None

    def scalar(self, statement):
        values = statement.compile(dialect=dialect()).params
        current = self.votes.get((values["job_id_1"], values["voter_id_1"]))
        return current[0] if current else None


@pytest.fixture
def app_and_votes(monkeypatch: pytest.MonkeyPatch):
    session = VoteSession()
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session

    async def run_inline(func, *args, **_kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_inline)
    yield app, session
    get_settings.cache_clear()


def test_create_switch_and_remove_vote_without_login(app_and_votes) -> None:
    app, session = app_and_votes
    path = f"/api/v1/jobs/{JOB_ID}/vote"

    created = send(app, "POST", path, {"voter_id": "anon-1", "vote": "agree"})
    assert created.status_code == 200
    assert created.json()["data"] == {"job_id": str(JOB_ID), "agree_count": 1,
                                      "disagree_count": 0, "my_vote": "agree"}
    assert session.votes[(JOB_ID, "anon-1")] == ("agree", None)

    switched = send(app, "POST", path, {"voter_id": "anon-1", "vote": "disagree", "reason": "Missing evidence"})
    assert switched.json()["data"] == {"job_id": str(JOB_ID), "agree_count": 0,
                                       "disagree_count": 1, "my_vote": "disagree"}
    assert session.votes[(JOB_ID, "anon-1")] == ("disagree", "Missing evidence")
    assert len(session.votes) == 1

    detail = send(app, "GET", f"/api/v1/jobs/{JOB_ID}?voter_id=anon-1")
    assert detail.json()["data"]["my_vote"] == "disagree"
    assert detail.json()["data"]["disagree_count"] == 1
    assert send(app, "GET", f"/api/v1/jobs/{JOB_ID}").json()["data"]["my_vote"] is None

    removed = send(app, "POST", path, {"voter_id": "anon-1", "vote": None})
    assert removed.json()["data"] == {"job_id": str(JOB_ID), "agree_count": 0,
                                      "disagree_count": 0, "my_vote": None}
    assert send(app, "POST", path, {"voter_id": "anon-1", "vote": None}).status_code == 200
    assert session.votes == {}


def test_vote_unknown_job_returns_404(app_and_votes) -> None:
    app, session = app_and_votes
    unknown_id = UUID(int=42)
    response = send(app, "POST", f"/api/v1/jobs/{unknown_id}/vote", {"voter_id": "anon-1", "vote": "agree"})
    assert response.status_code == 404
    assert response.json() == {"code": 404, "status": "error", "messages": "Job not found", "data": None}
    assert session.votes == {}
