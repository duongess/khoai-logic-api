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
uvicorn khoai_logic_api.main:app --host 0.0.0.0 --port "${PORT:-8000}"
```

Check `GET http://localhost:8000/api/v1/health` or open `/docs`. Health is a liveness endpoint and does not check PostgreSQL or the runner. Client job endpoints are currently open and return `503` when PostgreSQL is not configured or available. `CLIENT_API_KEY` is not enforced. Set the same nonempty `RUNNER_API_KEY` in both services so the runner can authenticate result callbacks.

```sh
curl -X POST http://localhost:8000/api/v1/verify \
  -H 'Content-Type: application/json' \
  -d '{"claim":"True","mode":"logic_only","source_urls":[],"is_public":false}'
```

The API returns `202` with a job ID. The runner posts the terminal result to the authenticated callback; poll `/api/v1/jobs/{job_id}` for the saved result, or list recent jobs at `/api/v1/jobs`. Dispatch uses an in-process background task, so this scaffold is intended for a single development instance; a durable worker should replace that mechanism before production use. See [docs/SPEC.md](docs/SPEC.md) for contracts and failure behavior.

## Docker

Build with `docker build -t khoai-logic-api .` and run with `docker run --env-file .env -p 8000:8000 khoai-logic-api`. Apply the SQL migration separately before submitting jobs. In a container, `RUNNER_BASE_URL` must resolve from that container rather than from the host shell.
