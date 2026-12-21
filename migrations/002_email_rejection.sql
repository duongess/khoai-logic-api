-- Add optional recipient and a terminal rejection state to existing databases.
BEGIN;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS email VARCHAR(320);
ALTER TABLE verification_jobs DROP CONSTRAINT IF EXISTS verification_jobs_status_check;
ALTER TABLE verification_jobs ADD CONSTRAINT verification_jobs_status_check
    CHECK (status IN ('queued', 'running', 'completed', 'failed', 'rejected'));
COMMIT;
