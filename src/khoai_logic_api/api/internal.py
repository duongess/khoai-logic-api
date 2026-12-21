"""Authenticated runner terminal callback route."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from khoai_logic_api.api.auth import require_runner_auth
from khoai_logic_api.db.session import get_session
from khoai_logic_api.schemas.jobs import RejectRequest, RunnerCallback
from khoai_logic_api.services.job_service import apply_runner_callback, reject_job, start_job

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/internal", dependencies=[Depends(require_runner_auth)])


@router.post("/jobs/{job_id}/start")
def job_start(job_id: UUID, session: Session = Depends(get_session)) -> dict[str, str]:
    """Record a runner start before manual verification begins."""

    try:
        status = start_job(session, job_id)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    if status is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if status != "running":
        raise HTTPException(status_code=409, detail="Job already has a terminal result")
    return {"status": "running"}


@router.post("/jobs/{job_id}/callback")
def job_callback(job_id: UUID, callback: RunnerCallback, session: Session = Depends(get_session)) -> dict[str, str]:
    """Store a validated result once and acknowledge safe retries."""

    if callback.result is not None and callback.result.job_id != job_id:
        logger.warning("Runner callback job ID mismatch for job %s", job_id)
        raise HTTPException(status_code=422, detail="Result job ID does not match path")
    try:
        if not apply_runner_callback(session, job_id, callback):
            logger.warning("Runner callback job ID not found: %s", job_id)
            raise HTTPException(status_code=404, detail="Job not found")
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}


@router.post("/jobs/{job_id}/reject")
def job_reject(job_id: UUID, request: RejectRequest, session: Session = Depends(get_session)) -> dict[str, str]:
    """Reject a queued or running job using the runner's shared key."""

    try:
        status = reject_job(session, job_id, request.reason)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    if status is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if status != "rejected":
        raise HTTPException(status_code=409, detail="Job already has a terminal result")
    return {"status": "rejected"}
