-- Store one current anonymous vote per job and voter.
BEGIN;
CREATE TABLE job_votes (
    id UUID PRIMARY KEY,
    job_id UUID NOT NULL REFERENCES verification_jobs (id) ON DELETE CASCADE,
    voter_id VARCHAR(128) NOT NULL,
    vote VARCHAR(8) NOT NULL CONSTRAINT job_votes_vote_check CHECK (vote IN ('agree', 'disagree')),
    reason VARCHAR(500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT job_votes_job_voter_key UNIQUE (job_id, voter_id)
);
CREATE INDEX job_votes_voter_id_idx ON job_votes (voter_id);
COMMIT;
