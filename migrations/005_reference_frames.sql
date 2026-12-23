BEGIN;
ALTER TABLE verification_jobs
    ADD COLUMN IF NOT EXISTS definitions_and_criteria JSONB,
    ADD COLUMN IF NOT EXISTS comparison_cases JSONB;
COMMIT;
