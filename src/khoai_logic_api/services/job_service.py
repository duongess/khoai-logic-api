"""Persist jobs and coordinate one background runner request."""

import logging
import re
import unicodedata
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only

from khoai_logic_api.clients.runner_client import RunnerClient, RunnerServiceError
from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob
from khoai_logic_api.db.session import new_session
from khoai_logic_api.schemas.jobs import RunnerCallback, VerifyRequest
from khoai_logic_api.services.email_sender import notify_job

logger = logging.getLogger(__name__)


def create_job(session: Session, request: VerifyRequest) -> VerificationJob:
    """Save the request before any runner work starts."""

    job = VerificationJob(
        claim=request.claim,
        email=request.email,
        mode=request.mode,
        source_urls=[str(url) for url in request.source_urls],
        is_public=request.is_public,
        status="queued",
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def _normalize_search_text(value: str) -> str:
    """Fold case and Vietnamese accents for claim search."""

    decomposed = unicodedata.normalize("NFKD", value.lower().replace("đ", "d"))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def list_jobs(session: Session, limit: int, offset: int, status: str | None = None,
              text: str | None = None) -> list[VerificationJob]:
    """Return filtered jobs with relevance or newest-first ordering."""

    statement = select(VerificationJob).options(load_only(
        VerificationJob.id, VerificationJob.claim, VerificationJob.status,
        VerificationJob.created_at, VerificationJob.updated_at,
        VerificationJob.started_at, VerificationJob.completed_at,
    ))
    if status is not None:
        statement = statement.where(VerificationJob.status == status)
    if text is None:
        statement = statement.order_by(VerificationJob.created_at.desc(), VerificationJob.id.desc()).limit(limit).offset(offset)
        return list(session.scalars(statement))

    query = _normalize_search_text(text).strip()
    query_tokens = set(re.findall(r"\w+", query))
    if not query_tokens:
        return []

    # Accent folding happens in Python, so score every status-matching row before pagination.
    scored = []
    for job in session.scalars(statement):
        claim = _normalize_search_text(job.claim)
        overlap = len(query_tokens & set(re.findall(r"\w+", claim)))
        score = overlap + (len(query_tokens) + 1 if query in claim else 0)
        if score:
            scored.append((score, job))
    scored.sort(key=lambda pair: (pair[0], pair[1].created_at, pair[1].id), reverse=True)
    return [job for _, job in scored[offset:offset + limit]]


def apply_runner_callback(session: Session, job_id: UUID, callback: RunnerCallback) -> bool:
    """Lock and replace the job result while preserving its first timestamps."""

    job = session.get(VerificationJob, job_id, with_for_update=True)
    if job is None:
        return False
    first_completion = job.completed_at is None
    job.status = callback.status
    job.verdict = callback.verdict
    if callback.result is not None:
        result = callback.result.model_dump(mode="json")
        job.sub_claims = [{key: value for key, value in item.items() if key != "evidence"}
                          for item in result["sub_claims"]]
        job.evidence = {key: item.model_dump(mode="json", exclude_none=True)
                        for key, item in callback.evidence.items()}
        job.lean_files = result["lean_files"]
        job.lean_report = result["lean_report"]
        job.summary = result["summary"]
        job.overall_note = result["overall_note"]
        job.definitions_and_criteria = result["definitions_and_criteria"]
        job.comparison_cases = result["comparison_cases"]
        job.result = {key: value for key, value in result.items() if key not in
                      ("sub_claims", "evidence", "lean_files", "lean_report", "summary", "overall_note",
                       "definitions_and_criteria", "comparison_cases")}
    else:
        job.sub_claims = job.evidence = job.lean_files = None
        job.lean_report = job.summary = job.overall_note = job.result = None
        job.definitions_and_criteria = job.comparison_cases = None
    job.error = callback.error
    now = datetime.now(timezone.utc)
    job.updated_at = now
    if first_completion:
        job.completed_at = now
    session.commit()
    if first_completion and job.status == "completed":
        notify_job(job)
    return True


def start_job(session: Session, job_id: UUID) -> str | None:
    """Mark a queued or replayed job running without replacing its first start."""

    job = session.get(VerificationJob, job_id, with_for_update=True)
    if job is None:
        return None
    was_terminal = job.status in ("completed", "failed", "rejected")
    if job.status != "running" or job.started_at is None:
        now = datetime.now(timezone.utc)
        if job.started_at is None and not was_terminal:
            job.started_at = now
        job.status = "running"
        job.updated_at = now
        session.commit()
    return job.status


def reject_job(session: Session, job_id: UUID, reason: str | None) -> str | None:
    """Reject a pending job once, preserving any earlier terminal result."""

    job = session.get(VerificationJob, job_id, with_for_update=True)
    if job is None:
        return None
    if job.status in ("completed", "failed", "rejected"):
        return job.status
    job.status = "rejected"
    job.error = reason or "Job rejected"
    job.updated_at = job.completed_at = datetime.now(timezone.utc)
    session.commit()
    notify_job(job)
    return job.status


def _save_dispatch_failure(job_id: UUID, error: str) -> None:
    """Record a definite dispatch failure without replacing callback data."""

    with new_session() as session:
        job = session.get(VerificationJob, job_id, with_for_update=True)
        if job is None or job.status != "running":
            return
        job.status = "failed"
        job.error = error
        job.updated_at = job.completed_at = datetime.now(timezone.utc)
        session.commit()


def dispatch_job(job_id: UUID) -> None:
    """Dispatch one queued job outside the DB session."""

    try:
        with new_session() as session:
            job = session.get(VerificationJob, job_id, with_for_update=True)
            if job is None or job.status != "queued":
                return
            request = VerifyRequest(
                claim=job.claim,
                mode=job.mode,
                source_urls=job.source_urls,
                is_public=job.is_public,
            )
            job.status = "running"
            job.started_at = job.updated_at = datetime.now(timezone.utc)
            session.commit()
        try:
            status_code = RunnerClient(get_settings()).verify(job_id, request)
            if status_code == 503:
                _save_dispatch_failure(job_id, "Runner returned HTTP 503")
        except RunnerServiceError as exc:
            # A timed-out request may still be running and deliver a callback.
            if not exc.may_complete:
                _save_dispatch_failure(job_id, str(exc))
    except SQLAlchemyError:
        # Never include connection exceptions: they can contain credentials.
        logger.error("Database operation failed for job %s", job_id)
