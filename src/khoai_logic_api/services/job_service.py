"""Persist jobs and coordinate one background runner request."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from khoai_logic_api.clients.runner_client import RunnerClient, RunnerServiceError
from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob
from khoai_logic_api.db.session import new_session
from khoai_logic_api.schemas.jobs import RunnerCallback, VerifyRequest

logger = logging.getLogger(__name__)


def create_job(session: Session, request: VerifyRequest) -> VerificationJob:
    """Save the request before any runner work starts."""

    job = VerificationJob(
        claim=request.claim,
        mode=request.mode,
        source_urls=[str(url) for url in request.source_urls],
        is_public=request.is_public,
        status="queued",
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def list_jobs(session: Session, limit: int, offset: int) -> list[VerificationJob]:
    """Return recent jobs in stable newest-first order."""

    statement = select(VerificationJob).order_by(VerificationJob.created_at.desc(), VerificationJob.id.desc()).limit(limit).offset(offset)
    return list(session.scalars(statement))


def apply_runner_callback(session: Session, job_id: UUID, callback: RunnerCallback) -> bool:
    """Lock the row so concurrent callback retries cannot replace terminal data."""

    job = session.get(VerificationJob, job_id, with_for_update=True)
    if job is None:
        return False
    if job.status in ("completed", "failed"):
        return True
    job.status = callback.status
    job.verdict = callback.verdict
    job.sub_claims = [item.model_dump(mode="json") for item in callback.sub_claims] if callback.sub_claims is not None else None
    job.evidence = {key: item.model_dump(mode="json", exclude_none=True) for key, item in callback.evidence.items()} if callback.evidence is not None else None
    job.lean_files = [item.model_dump(mode="json") for item in callback.lean_files] if callback.lean_files is not None else None
    job.result = callback.result.model_dump(mode="json") if callback.result is not None else None
    job.error = callback.error
    job.updated_at = job.completed_at = datetime.now(timezone.utc)
    session.commit()
    return True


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
