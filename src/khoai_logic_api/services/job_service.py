"""Persist jobs and coordinate one background runner request."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from khoai_logic_api.clients.runner_client import RunnerClient, RunnerReply, RunnerServiceError
from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob
from khoai_logic_api.db.session import new_session
from khoai_logic_api.schemas.jobs import VerifyRequest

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


def _save_result(job_id: UUID, reply: RunnerReply | None, error: str | None) -> None:
    """Store final state in a separate session from the create request."""

    with new_session() as session:
        job = session.get(VerificationJob, job_id)
        if job is None:
            return
        if reply is not None:
            result = reply.result
            job.result = result.model_dump(mode="json")
            job.verdict = result.status
            job.sub_claims = [item.model_dump(mode="json") for item in result.sub_claims]
            job.evidence = {item.id: item.evidence.model_dump(mode="json", exclude_none=True) for item in result.sub_claims}
            job.lean_files = [item.model_dump(mode="json") for item in result.lean_files]
        job.status = "failed" if error else "completed"
        job.error = error
        job.completed_at = datetime.now(timezone.utc)
        session.commit()


def dispatch_job(job_id: UUID) -> None:
    """Move queued to running, then call the runner outside the DB session."""

    try:
        with new_session() as session:
            job = session.get(VerificationJob, job_id)
            if job is None or job.status != "queued":
                return
            request = VerifyRequest(
                claim=job.claim,
                mode=job.mode,
                source_urls=job.source_urls,
                is_public=job.is_public,
            )
            job.status = "running"
            job.started_at = datetime.now(timezone.utc)
            session.commit()
        try:
            reply = RunnerClient(get_settings()).verify(job_id, request)
            error = "Runner returned HTTP 503" if reply.status_code == 503 else None
        except RunnerServiceError as exc:
            reply = None
            error = str(exc)
        _save_result(job_id, reply, error)
    except SQLAlchemyError:
        # Never include connection exceptions: they can contain credentials.
        logger.error("Database operation failed for job %s", job_id)
