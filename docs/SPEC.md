# Khoai Logic API service specification

## Boundary

`khoai-logic-api` is an independent FastAPI gateway and job store. It validates client JSON, persists job state and the latest result in Supabase PostgreSQL, calls `khoai-logic-runner` over HTTP, and serves saved records. Client job routes are currently open; the runner callback is authenticated. The runner owns all model orchestration, evidence research, formalization, and Lean 4 sandbox execution. This service never imports runner implementation modules or runs model or Lean code.

When dispatch is triggered, the API sends a job to the runner demo API `POST /verify` with `{job_id, claim_text, source_urls, mode, is_public}`, `Authorization: Bearer <RUNNER_API_KEY>`, and `X-Callback-Required: 1`. The runner authenticates every `/verify` request; the marker makes it send the terminal outcome to the API callback. Direct demo requests without the marker still receive the typed `VerificationOutput` response and do not send callbacks, but also require the bearer key. The API does not use the `/verify` response body as a stored result.

## Configuration and deployment

Python 3.12, FastAPI, SQLAlchemy, psycopg3, and httpx are the runtime stack. `DATABASE_URL` is a Supabase PostgreSQL connection string; SQLAlchemy selects the psycopg3 driver. Apply `migrations/001_init.sql`, `migrations/002_email_rejection.sql`, `migrations/003_job_votes.sql`, and `migrations/004_canonical_result.sql`, then `migrations/005_reference_frames.sql` before accepting jobs. Migration 004 moves report fields into top-level columns and removes their nested copies while preserving existing rows. Migration 005 adds nullable top-level JSONB reference fields and leaves older rows readable as null. The application does not create tables at startup. `RUNNER_BASE_URL` points to the runner's HTTP origin, and `RUNNER_TIMEOUT_SECONDS` controls its request timeout. The default of 3000 seconds permits the current long-running runner workflow; connect timeout is at most 10 seconds. Set the same nonempty `RUNNER_API_KEY` in both services for outgoing runner dispatch and incoming callback authentication. `REQUIRE_RUNNER_APPROVAL` is a boolean that defaults to `true`: jobs remain queued until an operator calls the runner directly. Set it to `false` to retain automatic dispatch after submission. `APP_ENV` and `PORT` are process settings. `CLIENT_API_KEY` is currently unused; client job routes are open regardless of its value. `/api/v1/health` remains public and reports process liveness only.

The scaffold dispatches one in-process FastAPI background task after each successful insert when `REQUIRE_RUNNER_APPROVAL=false`. It is suitable for a single development process. A process crash can leave a job `queued` or `running`, and tasks are not retried automatically. A production deployment needs a durable worker or queue and restart recovery before relying on this service for guaranteed delivery.

## PostgreSQL schema

`verification_jobs` is the service-owned job table. One row is one historical request; listing rows provides job history. The raw SQL migration is authoritative and matches the ORM model.

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | UUID primary key | API-generated job ID |
| `claim` | text | Trimmed submitted claim |
| `email` | varchar(320), nullable | Optional notification recipient |
| `mode` | varchar(20) | `full` or `logic_only` |
| `source_urls` | jsonb array | Submitted HTTP(S) source URLs |
| `is_public` | boolean | Forwarded runner visibility flag |
| `status` | varchar(20) | `queued`, `running`, `completed`, `failed`, or `rejected` |
| `verdict` | varchar(20), nullable | Runner completion classification: `complete` or `partial` |
| `sub_claims` | jsonb, nullable | Validated runner sub-claims without embedded evidence |
| `evidence` | jsonb, nullable | Sole evidence map, keyed by sub-claim ID |
| `lean_files` | jsonb, nullable | Runner-returned Lean artifacts; stored only, never executed here |
| `definitions_and_criteria` | jsonb, nullable | Source-linked reference terms and criteria |
| `comparison_cases` | jsonb, nullable | Positive and negative reference cases |
| `lean_report`, `summary`, `overall_note` | text, nullable | Runner report text |
| `result` | jsonb, nullable | Runner metadata only: job ID, status, reason, and verification time |
| `error` | text, nullable | Safe failure summary without credentials or raw upstream body |
| `created_at`, `updated_at` | timestamptz | Insert and most recent application update |
| `started_at`, `completed_at` | timestamptz, nullable | Runner dispatch and terminal-state times |

Indexes cover recent listing and status lookup. The application sets `updated_at` on updates; direct SQL writers must set it themselves.

`job_votes` stores one current anonymous choice per `(job_id, voter_id)`. Its `job_id` references `verification_jobs.id` with cascading deletion. `voter_id` is an indexed string up to 128 characters; clients should generate and retain a random UUID. `vote` is constrained to `agree` or `disagree`, and optional `reason` is at most 500 characters and stored only for `disagree`. The table has UUID `id` and creation and update timestamps.

## Client API

All routes are under `/api/v1`. `/docs` and `/openapi.json` are generated by FastAPI. `POST /verify`, `GET /jobs`, `GET /jobs/{job_id}`, and `POST /jobs/{job_id}/vote` require no API key header or login. The internal start, callback, and rejection routes require `RUNNER_API_KEY`.

Every API route returns `{"code":<HTTP status>,"status":"success"|"error","messages":"<short English message>","data":<payload or null>}`. Success keeps the endpoint payload unchanged inside `data`; every error uses `data: null`, including validation and server errors. The generated Swagger and OpenAPI assets remain usable outside this route envelope.

### `GET /api/v1/health`

Returns `200` with `data: {"status":"ok"}`. It does not probe dependencies.

### `POST /api/v1/verify`

Accepts JSON:

```json
{"claim":"A claim to check","mode":"logic_only","source_urls":[],"is_public":false}
```

`claim` is a nonblank trimmed string up to 10,000 characters. `mode` defaults to `full`. `source_urls` defaults to `[]`, contains at most eight HTTP(S) URLs, and `is_public` defaults to `false`. Optional `email` accepts a string up to 320 characters, including an empty string, or `null`; it is stored but omitted from public job responses. Extra fields and invalid types are rejected with `422`. The API always inserts a `queued` row and returns `202` with a `Location: /api/v1/jobs/{id}` header. `data` includes `job_id` and the `JobResponse` fields below, with result fields initially `null`. After a successful commit, a syntactically valid nonempty email schedules a Vietnamese submission confirmation with a short claim snippet, job ID, and web `/jobs/{id}` link. Invalid or empty addresses do not schedule an email and retain the existing request contract. With the default approval setting, the job remains queued until a runner callback. With `REQUIRE_RUNNER_APPROVAL=false`, dispatch begins after the response has been sent.

### `GET /api/v1/jobs`

Returns `200` with a JSON array of compact job objects in `data`. Each object has only `id`, `text` (the saved `claim`), `created_at`, `updated_at`, `started_at`, `completed_at`, and `status`. `limit` defaults to 20 and accepts 1 through 100. `offset` defaults to 0 and must be nonnegative. Optional `status` matches one of `queued`, `running`, `completed`, `failed`, or `rejected`. Optional `text` searches claim text after lowercasing and removing Vietnamese accents (including mapping `đ` to `d`); normalized phrase matches rank above token overlap, and zero-score jobs are excluded. Without `text`, jobs are newest first. With `text`, jobs are ordered by relevance descending, then creation time descending. Filtering and sorting happen before pagination. There is no per-user ownership filtering in the scaffold.

### `GET /api/v1/jobs/{job_id}`

Returns one `JobResponse` in `data` with additional `agree_count`, `disagree_count`, and `my_vote` fields. Counts are zero when no votes exist. `my_vote` is `null` unless an optional `voter_id` query parameter identifies an existing vote. An unknown job UUID returns `404`; an invalid UUID returns `422`.

### `POST /api/v1/jobs/{job_id}/vote`

Accepts JSON such as `{"voter_id":"client-generated-uuid","vote":"agree","reason":null}` without login. `vote` may be `agree`, `disagree`, or `null`. `voter_id` is a nonblank string of up to 128 characters, and `reason` is optional and limited to 500 characters. An `agree` vote stores no reason. A non-null vote creates or replaces this voter's vote on the job; `null` removes it. Sending `null` twice succeeds. The response `data` contains `job_id`, `agree_count`, `disagree_count`, and `my_vote` for the supplied voter. Unknown jobs return `404`; invalid bodies return `422`.

### `JobResponse`

The create route's `data` also includes `job_id`, equal to `id`. A terminal job may have a full `result` even when its `status` is `failed`, if the runner returned a typed partial result with HTTP 503. The example below is the `data` object, not the outer envelope.

```json
{
  "id": "12345678-1234-5678-1234-567812345678",
  "claim": "A claim to check",
  "mode": "logic_only",
  "source_urls": [],
  "is_public": false,
  "status": "queued",
  "verdict": null,
  "sub_claims": null,
  "evidence": null,
  "lean_files": null,
  "lean_report": null,
  "summary": null,
  "overall_note": null,
  "definitions_and_criteria": null,
  "comparison_cases": null,
  "result": null,
  "error": null,
  "created_at": "2026-12-21T00:00:00Z",
  "updated_at": "2026-12-21T00:00:00Z",
  "started_at": null,
  "completed_at": null
}
```

A saved job stores `sub_claims`, `evidence`, `lean_files`, `lean_report`, `summary`, `overall_note`, `definitions_and_criteria`, and `comparison_cases` at the top level only. Each sub-claim references its evidence through its `id`; `result` contains only runner metadata. The incoming runner result follows its `VerificationOutput` JSON contract. Each incoming sub-claim includes `id`, affirmative `text`, an exact source `quote`, `lean_verdict`, `axioms_used`, `evidence`, and `explanation`; the saved job moves that evidence to the top-level map. The API also accepts older results without `quote` as an empty legacy value. `lean_verdict` may be `PROVED`, `REFUTED`, `GAP`, or `SKIPPED`; it concerns formal inference logic only. `SKIPPED` means no Lean theorem applies. Evidence includes an independent empirical `status`, three query strings, and candidate records. Lean `REFUTED` does not refute an empirical fact. Lean files include `path`, `sha256`, and `content`. The API stores these as data and returns them without interpreting Lean proofs.

### `POST /api/v1/internal/jobs/{job_id}/start`

The runner sends `X-API-Key: <RUNNER_API_KEY>` before verification when callbacks are enabled. For a queued job, the API stores `started_at` and moves it to `running`. A replay of a completed, failed, or rejected job also moves it to `running` while preserving its existing `started_at` and `completed_at`. A running job with an existing start time is acknowledged without changing that time. Unknown jobs return `404`. The response uses the standard envelope.

### `POST /api/v1/internal/jobs/{job_id}/callback`

The runner sends `X-API-Key: <RUNNER_API_KEY>`. A missing, invalid, or unconfigured key returns `401`; this route does not use `CLIENT_API_KEY`. The JSON body has `status` (`completed` or `failed`), `verdict` (`complete`, `partial`, or `null`), `sub_claims`, `evidence`, `lean_files`, optional `definitions_and_criteria` and `comparison_cases`, `result`, and `error`. A completed callback requires a full typed `VerificationOutput` in `result`, matching `verdict`, sub-claims, evidence, and Lean files, with `error: null`. A failed callback requires a safe nonempty `error`; it may carry a typed partial result with matching fields, or null result fields. The result's `job_id` must equal the URL UUID. Invalid bodies return `422`.

An unknown UUID returns `404`. Every valid callback locks the row, replaces the stored status and result fields, updates `updated_at`, leaves `started_at` unchanged, and returns `200` with `data: {"status":"ok"}`. It sets `completed_at` only when that field is still null. Replays overwrite prior completed, failed, or rejected results. The first completed callback triggers one best-effort report email when a recipient is present; failed callbacks and later callbacks send no email. Database errors return `503`. Safe logs distinguish callback authorization failure from an unknown or mismatched job ID without recording keys or request bodies.

### `POST /api/v1/internal/jobs/{job_id}/reject`

The runner sends `X-API-Key: <RUNNER_API_KEY>` and an optional JSON `reason` string of up to 2000 characters. The route rejects a queued or running job, stores the reason in `error` (or `Job rejected` when absent), and sets terminal timestamps. It returns `200` with `data: {"status":"rejected"}`. Repeated rejection is idempotent. An unknown job returns `404`; an already completed or failed job returns `409`. The first rejection commit sends an optional formal Vietnamese email with the reason and job link.

## State transitions and failure handling

Manual verification moves a job from `queued` to `running` when the runner sends its start notification, then to `completed` or `failed` on callback. A replay moves a terminal job back to `running` and replaces its result in the same row when the callback arrives. If the start notification cannot reach the API, the callback still stores the result and leaves `started_at` unchanged. Automatic dispatch first moves it to `running`. A runner `partial` result is still `completed` unless it comes from the runner's AI 1 HTTP 503 path; that callback stores the typed partial result as `failed` with `error: "Runner returned HTTP 503"`. The callback validates every result field before marking a job terminal. A definite dispatch failure, such as a runner HTTP 502 response, marks a still-running job `failed` with a safe error. An ambiguous transport timeout leaves it `running` because the runner may still deliver a callback. The first terminal state sets `completed_at`; replay preserves it. Email sending is disabled by default with `EMAIL_ENABLED=false`; when enabled, `SMTP_HOST` and `SMTP_FROM` are required, `SMTP_PORT` defaults to 587, and `SMTP_USER` and `SMTP_PASSWORD` must be supplied together if authentication is needed. Port 465 uses implicit TLS and port 587 uses STARTTLS. `WEB_BASE_URL` must be a valid public HTTP(S) web origin for all notification links; if it is absent or invalid, email is skipped. Only submission, completed, and rejected notifications are sent, in formal Vietnamese. Missing settings or delivery errors are logged without changing the saved job or its creation response.

The client receives `404` for an unknown job, `422` for invalid client JSON or parameters, and `503` for a missing or unavailable database. The create route returns `202` only after its insert commits. Background runner failures are read through the job detail route. The callback returns `401` when `X-API-Key` is missing or invalid.

Runner requests use `RUNNER_TIMEOUT_SECONDS` for bounded connect and response waits. The client logs only the job ID and safe failure category or upstream status code. It never logs request or response bodies, authorization headers, API keys, or database connection strings. Stored dispatch errors are fixed safe strings and never copy raw upstream error bodies. SQLAlchemy parameter logging is disabled. Operators should also keep framework debug HTTP logging disabled around credentials.
