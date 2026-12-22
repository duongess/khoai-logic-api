"""Create and inspect persisted verification jobs."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob
from khoai_logic_api.db.session import get_session
from khoai_logic_api.schemas.jobs import (JobDetailResponse, JobListItem, JobResponse,
                                          VerifyRequest, VerifyResponse, VoteRequest, VoteResponse)
from khoai_logic_api.services.email_sender import is_valid_email, notify_submission
from khoai_logic_api.services.job_service import create_job, dispatch_job, list_jobs
from khoai_logic_api.services.vote_service import set_vote, vote_summary

# Client job routes are open; internal callbacks use a separate authenticated router.
router = APIRouter(prefix="/api/v1")


@router.post("/verify", response_model=VerifyResponse, status_code=202)
def verify(request: VerifyRequest, background_tasks: BackgroundTasks, response: Response, session: Session = Depends(get_session)) -> VerificationJob:
    """Persist a queued job and dispatch only when approval is disabled."""

    try:
        job = create_job(session, request)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    if is_valid_email(job.email):
        background_tasks.add_task(notify_submission, job.id, job.email, job.claim)
    # Manual approval leaves the committed row queued for a direct runner request.
    if not get_settings().require_runner_approval:
        background_tasks.add_task(dispatch_job, job.id)
    return job


@router.get("/jobs", response_model=list[JobListItem])
def jobs(limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0),
         status: Literal["queued", "running", "completed", "failed", "rejected"] | None = Query(default=None),
         text: str | None = Query(default=None), session: Session = Depends(get_session)) -> list[VerificationJob]:
    """List saved jobs with optional status and relevance search."""

    try:
        return list_jobs(session, limit, offset, status, text)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc


@router.get("/jobs/{job_id}", response_model=JobDetailResponse)
def job_detail(job_id: UUID, voter_id: str | None = Query(default=None, min_length=1, max_length=128),
               session: Session = Depends(get_session)) -> JobDetailResponse:
    """Return one saved job or a stable 404."""

    try:
        job = session.get(VerificationJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        normalized_voter_id = (voter_id.strip() or None) if voter_id is not None else None
        agree_count, disagree_count, my_vote = vote_summary(session, job_id, normalized_voter_id)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return JobDetailResponse.model_validate({
        **JobResponse.model_validate(job).model_dump(),
        "agree_count": agree_count, "disagree_count": disagree_count, "my_vote": my_vote,
    })


@router.post("/jobs/{job_id}/vote", response_model=VoteResponse)
def vote_on_job(job_id: UUID, request: VoteRequest, session: Session = Depends(get_session)) -> VoteResponse:
    """Create, switch, or remove an anonymous vote without login."""

    try:
        result = set_vote(session, job_id, request)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return result
