# Deployment Architecture

**Date:** 2026-11-21 (updated 2026-11-29)
**Sources:** `render.yaml`, `vercel.json`, `app/core/config.py`, `wsgi.py`, `sandbox/Dockerfile`, `MIGRATION.md`, `docs/RELEASE_PROCESS.md`.

## 1. Canonical deployment

The canonical production target is the **Render web service** declared in `render.yaml`:

| Setting | Value |
|---|---|
| Service | `ruach-learning-app`, Python, Render free plan |
| Branch / deploy | `main`, `autoDeploy: true` |
| Build | `pip install -r requirements.txt` |
| Start | `gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --worker-class gthread --timeout 60` |
| Health check | `/healthz`, a lightweight liveness endpoint |
| Python | 3.13.5 |
| App mode | `APP_ENV=production`, `FLASK_DEBUG=0` |

The service sleeps after roughly 15 minutes of inactivity on the free plan; `render.yaml` documents an external keep-alive ping to `/healthz` every ~5 minutes as an interim measure. Upgrading the plan is the long-term fix.

## 2. Vercel path

`vercel.json` defines an alternate serverless entry for `index.py` with a 60-second maximum duration and 1024 MB memory. The factory detects Vercel (`VERCEL`, `VERCEL_ENV`, or `/var/task`) and moves Flask's instance path to `/tmp/learning_app_instance` because the deployment bundle is read-only. Vercel is configured as a deployment option, not the documented primary environment.

## 3. External dependencies

| Dependency | Production arrangement | Failure/fallback behaviour |
|---|---|---|
| PostgreSQL / Neon | Required. `DATABASE_URL` must be the pooled connection string; production startup refuses to run without a Postgres URL. | No SQLite fallback in production; SQLite is development/test only. |
| Redis | Optional managed endpoint via `REDIS_URL` | AI cache and rate limiting use bounded local state if absent or unavailable. |
| Object storage | Cloudflare R2 via S3-compatible API, `STORAGE_BACKEND=s3` | Production warns when storage is not S3 because Render disk is ephemeral. |
| Gemini / OpenRouter | API keys and model names configured as environment variables | Provider fallback, cooldown and retry logic remain in `app/gemini.py` / `app/openrouter.py`; `app/ai/` adds task routing, normalized responses and telemetry on top. `AI_TASK_ROUTES`, `AI_MODEL_COSTS` and `AI_PROMPT_VERSION_OVERRIDES` are optional JSON env vars declared on both services. |
| Google OAuth / Gmail / Twilio | Environment-provided credentials | Missing OAuth config is reflected in shell state and AI error responses. |
| GitHub App webhook | `GITHUB_WEBHOOK_SECRET` | Unset webhook is refused; manual checks-URL verification remains. |
| Credential signing | `CREDENTIAL_ED25519_*_B64` | VC downloads return a controlled 503 when keys are absent. |

Database pooling is tuned in `render.yaml` (pool size 5, overflow 10, recycle 300s, connect timeout 10s). `app/core/config.py` forces `sslmode=require` for external Postgres URLs in production and normalises `postgres://` / `postgresql://` to Psycopg 3.

## 4. Processes declared by the current blueprint

`render.yaml` declares four process types; all start from `main` with
`autoDeploy: true` and share the same Postgres/secret configuration. A
declaration is not production deployment evidence: verify each service,
heartbeat and plan in the release record before treating it as live.

| Process | Start command | Responsibility | Queue |
|---|---|---|---|
| `ruach-learning-app` (web) | `gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --worker-class gthread --timeout 60` | HTTP/learner journeys, enqueues work only | — |
| `ruach-ai-worker` | `python -m app.workers.ai_worker` | AI generation, project review handlers | `ai_background_job` |
| `ruach-ml-worker` | `python -m app.workers.ml_worker` | ML dataset profiles and metric comparisons | `ml_background_job` (independent — ADR-021) |
| `ruach-scheduler` | `python -m app.workers.scheduler` | Bounded maintenance passes | — |

The web process never executes learner code or ML/AI jobs. All workers use
`app/workers/lifecycle.py` for SIGTERM/SIGINT and publish heartbeats to
`service_heartbeat`. `render.yaml` still declares `plan: free` for every
service; hosting-plan support for background workers, restart policy and
resource limits is an owner verification gate, not a repository fact.

**Judge workload (external):** no judge worker service is declared on Render
because the plan cannot provide the sibling Docker daemon this design requires.
The independently startable worker is `python -m app.workers.judge_worker`, with
CLI `flask process-submissions` / `flask judge-worker-health`; see
`M3_EXECUTION_ARCHITECTURE.md` and ADR-016/019. `JUDGE_SUBMISSIONS_ENABLED=false`
stays on the web service until a container-capable host is verified. A
`systemd` unit approach for that host is described in `docs/OPERATIONS_RUNBOOK.md`.

AI generation is available through `app/ai/gateway.py` in both web and AI
worker processes; no separate gateway service is required.

## 5. Migrations and release flow

- Migrations remain a guarded manual workflow; `render.yaml` deliberately has no `preDeployCommand` (see `MIGRATION.md`), so all approved migrations, including the AI, ML queue/idempotency/correlation and maintenance revisions, must be applied before workers are started.
- `MIGRATION.md` and `docs/RELEASE_PROCESS.md` describe the Neon pooled/direct connection split and manual migration procedure.
- A single intended Alembic head is mandatory. The current uncommitted
  workspace resolves to `q5r6s7t8u9v0` with the ML-correlation revision
  `p4q5r6s7t8u9` in its ancestry, but `flask db check` is not clean there.
  Do not treat a documentation head or an uncommitted graph as the approved
  release head. Verify `flask db current`, `flask db heads` and `flask db
  check` against the approved commit and the direct Neon URL before
  deployment; see `docs/RELEASE_STATUS.md` for the release decision and
  `docs/MIGRATION_HEAD_RECONCILIATION.md` for earlier reconciliation history.
- Release packaging uses `scripts/export_release_source.sh`, which exports committed source only, scans paths and content, writes a manifest and SHA-256 checksum, and fails closed.

## 6. Production safety checks in code

`app/core/config.py` refuses to start production without:

- `SECRET_KEY`
- `TOKEN_ENCRYPTION_KEY`
- A persistent PostgreSQL URL

It also installs ProxyFix so OAuth callbacks use the forwarded HTTPS scheme, sets secure session/remember cookies in production, and keeps session lifetime at 14 days.
