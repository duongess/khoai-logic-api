-- Store client requests and the validated runner result in PostgreSQL.
CREATE TABLE IF NOT EXISTS verification_jobs (
    id UUID PRIMARY KEY,
    claim TEXT NOT NULL,
    mode VARCHAR(20) NOT NULL CHECK (mode IN ('full', 'logic_only')),
    source_urls JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_public BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    verdict VARCHAR(20) CHECK (verdict IN ('complete', 'partial')),
    sub_claims JSONB,
    evidence JSONB,
    lean_files JSONB,
    result JSONB,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    CONSTRAINT verification_jobs_source_urls_array CHECK (jsonb_typeof(source_urls) = 'array')
);

-- Support recent-job listing and later status-based maintenance.
CREATE INDEX IF NOT EXISTS verification_jobs_recent_idx ON verification_jobs (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS verification_jobs_status_idx ON verification_jobs (status);
