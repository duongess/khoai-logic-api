# khoai-logic-api

FastAPI gateway for verification jobs. It validates client requests, stores jobs in Supabase PostgreSQL, sends work to `khoai-logic-runner` over HTTP, and serves saved results. The runner owns model orchestration and Lean execution.

## Local setup

Use Python 3.12 and a PostgreSQL database. The runner demo API must be reachable at `RUNNER_BASE_URL`.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env
```

Set the values in `.env`, then load them and apply the migration. Use a Supabase PostgreSQL connection string for `DATABASE_URL`; URL encode special characters in its password. The database user needs permission to create tables and indexes for the migration.

```sh
set -a
. ./.env
set +a
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/001_init.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/002_email_rejection.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/003_job_votes.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/004_canonical_result.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/005_reference_frames.sql
uvicorn khoai_logic_api.main:app --host 0.0.0.0 --port "${PORT:-8000}"
```

Check `GET http://localhost:8000/api/v1/health` or open `/docs`. Health is a liveness endpoint and does not check PostgreSQL or the runner. Client job endpoints are currently open and return `503` when PostgreSQL is not configured or available. `CLIENT_API_KEY` is not enforced. Set the same nonempty `RUNNER_API_KEY` in both services so the runner can authenticate result callbacks.

API responses use `{"code":200,"status":"success","messages":"Request completed successfully.","data":...}`. Successful job payloads are in `data`; errors have `data: null`.

```sh
curl -X POST http://localhost:8000/api/v1/verify \
  -H 'Content-Type: application/json' \
  -d '{"claim":"True","mode":"logic_only","source_urls":[],"is_public":false}'
```

The API returns `202` with `job_id` and a queued job. With the default
`REQUIRE_RUNNER_APPROVAL=true`, use that ID to trigger the runner manually:

```sh
set -a
. ./.env
set +a
curl -X POST http://localhost:5000/verify \
  -H "Authorization: Bearer $RUNNER_API_KEY" \
  -H 'X-Callback-Required: 1' \
  -H 'Content-Type: application/json' \
  -d '{"job_id":"<job_id>","claim_text":"True","source_urls":[],"mode":"logic_only","is_public":false}'
```

The request body must use the saved job ID and the same claim fields. The runner first sends an authenticated start notification, which records `started_at`, then
posts the terminal result to the authenticated callback. Set
`REQUIRE_RUNNER_APPROVAL=false` for automatic dispatch after submission. Poll
`/api/v1/jobs/{job_id}` for the saved result, or list recent jobs at
`/api/v1/jobs`. Automatic dispatch uses an in-process background task, so this scaffold is
intended for a single development instance; a durable worker should replace that
mechanism before production use. See [docs/SPEC.md](docs/SPEC.md) for contracts
and failure behavior.

Add `"email":"person@example.com"` to the verification request to receive three possible notifications: a submission confirmation after the job is saved, a completed report notice, or a rejection notice. Failed jobs do not send an email. All three messages use formal Vietnamese and link to `/jobs/{id}`. Email is optional; set `EMAIL_ENABLED=true` and configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and any required `SMTP_USER` and `SMTP_PASSWORD`. Set `WEB_BASE_URL` to the public web origin in the API environment; without a valid HTTP(S) origin, notification emails are skipped. Submission email runs in the background, and SMTP failures do not change the `202` response or saved job. To reject a queued job, call the runner's authenticated `POST /reject` with its `job_id` and an optional `reason`.

## Docker

With the runner Compose service publishing port 5000 on the Docker host, run:

```sh
docker compose up --build
```

The API Compose service loads `.env` and sets `RUNNER_BASE_URL` to
`http://host.docker.internal:5000`, which resolves from inside the API container.
The runner uses `http://host.docker.internal:8000` to send callbacks to this API.
Open `http://127.0.0.1:8000/docs` from the host. Apply the SQL migration
separately before submitting jobs.

For a standalone container, use the same runner address:

```sh
docker build -t khoai-logic-api .
docker run --env-file .env --add-host=host.docker.internal:host-gateway \
  -e RUNNER_BASE_URL=http://host.docker.internal:5000 -p 8000:8000 khoai-logic-api
```
