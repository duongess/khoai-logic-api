-- Move report fields out of result and keep each value in one top-level column.
BEGIN;
ALTER TABLE verification_jobs
    ADD COLUMN IF NOT EXISTS lean_report TEXT,
    ADD COLUMN IF NOT EXISTS summary TEXT,
    ADD COLUMN IF NOT EXISTS overall_note TEXT;

UPDATE verification_jobs AS jobs
SET sub_claims = CASE
        WHEN jobs.sub_claims IS NOT NULL OR jobs.result ? 'sub_claims' THEN (
            SELECT COALESCE(jsonb_agg(claim.value - 'evidence' ORDER BY claim.ordinality), '[]'::jsonb)
            FROM jsonb_array_elements(COALESCE(jobs.sub_claims, jobs.result->'sub_claims', '[]'::jsonb))
                WITH ORDINALITY AS claim(value, ordinality)
        )
        ELSE NULL
    END,
    evidence = COALESCE(jobs.evidence, jobs.result->'evidence', (
        SELECT jsonb_object_agg(claim.value->>'id', claim.value->'evidence')
        FROM jsonb_array_elements(COALESCE(jobs.result->'sub_claims', '[]'::jsonb)) AS claim(value)
    )),
    lean_files = COALESCE(jobs.lean_files, jobs.result->'lean_files'),
    lean_report = COALESCE(jobs.lean_report, jobs.result->>'lean_report'),
    summary = COALESCE(jobs.summary, jobs.result->>'summary'),
    overall_note = COALESCE(jobs.overall_note, jobs.result->>'overall_note'),
    result = jobs.result - ARRAY['sub_claims', 'evidence', 'lean_files', 'lean_report', 'summary', 'overall_note']
WHERE jobs.result ?| ARRAY['sub_claims', 'evidence', 'lean_files', 'lean_report', 'summary', 'overall_note'];
COMMIT;
