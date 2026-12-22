"""Persist anonymous votes and read job vote totals."""

from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from khoai_logic_api.db.models import JobVote, VerificationJob
from khoai_logic_api.schemas.jobs import VoteRequest, VoteResponse


def vote_summary(session: Session, job_id: UUID, voter_id: str | None = None) -> tuple[int, int, str | None]:
    """Read aggregate counts and, when requested, the voter's current choice."""

    counts = dict(session.execute(
        select(JobVote.vote, func.count(JobVote.id))
        .where(JobVote.job_id == job_id)
        .group_by(JobVote.vote)
    ).all())
    my_vote = session.scalar(
        select(JobVote.vote).where(JobVote.job_id == job_id, JobVote.voter_id == voter_id)
    ) if voter_id is not None else None
    return counts.get("agree", 0), counts.get("disagree", 0), my_vote


def set_vote(session: Session, job_id: UUID, request: VoteRequest) -> VoteResponse | None:
    """Set or remove one voter's choice, returning None for an unknown job."""

    if session.get(VerificationJob, job_id) is None:
        return None
    if request.vote is None:
        session.execute(delete(JobVote).where(JobVote.job_id == job_id, JobVote.voter_id == request.voter_id))
    else:
        values = {
            "id": uuid4(),
            "job_id": job_id,
            "voter_id": request.voter_id,
            "vote": request.vote,
            "reason": request.reason if request.vote == "disagree" else None,
        }
        statement = insert(JobVote).values(**values)
        session.execute(statement.on_conflict_do_update(
            constraint="job_votes_job_voter_key",
            set_={"vote": statement.excluded.vote, "reason": statement.excluded.reason, "updated_at": func.now()},
        ))
    session.commit()
    agree_count, disagree_count, my_vote = vote_summary(session, job_id, request.voter_id)
    return VoteResponse(job_id=job_id, agree_count=agree_count,
                        disagree_count=disagree_count, my_vote=my_vote)
