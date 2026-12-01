# RUACH LMS — Architecture Evolution 1.0 Status (Authoritative)

**Release:** Architecture Evolution 1.0 — "One platform. Clear boundaries. Independent workloads."
**Baseline:** Release 1.1.0 (commit `41d1d16` audit baseline; production at `h4i5j6k7l8m9` migration head)
**Authoritative for:** milestone status, verification evidence, exit decisions for THIS release

> `goals.md`, `milestones.md`, `implementation_plan.md` define the intended
> work for Architecture Evolution 1.0. This file is the ONLY status record
> for it. The previous 1.1 status history lives in `docs/releases/1.1.0.md`
> and git history; do not duplicate milestone progress in other documents.
> A milestone is complete only when its exit criteria are demonstrated.

## Status legend

- `NOT STARTED` — no work begun
- `IN PROGRESS` — work underway, exit criteria not demonstrated
- `PARTIAL` — implementation exists, important criteria missing
- `EXIT REVIEW` — implementation complete, awaiting verification/decision
- `COMPLETE` — exit criteria demonstrated with evidence below

## Milestone board

| ID | Milestone | Priority | Status | Started | Completed |
|----|-----------|----------|--------|---------|-----------|
| M0 | Architecture Audit and Baseline | Critical | COMPLETE | 2026-11-21 | 2026-11-24 |
| M1 | Modular Architecture Foundation | Critical | EXIT REVIEW | 2026-11-21 | — |
| M2 | Domain Boundaries and Data Ownership | Critical | EXIT REVIEW | 2026-11-24 | — |
| M3 | Independent AI and ML Domain Architecture | Critical | EXIT REVIEW | 2026-11-21 | — |
| M4 | Background Processing Infrastructure | Critical | EXIT REVIEW | 2026-11-22 | — |
| M5 | AI and ML Workload Isolation | Critical | EXIT REVIEW (ML worker implemented; deploy pending) | 2026-11-23 | — |
| M6 | Code Execution and Sandbox Hardening | Critical | EXIT REVIEW (live Docker host is owner dependency) | 2026-11-22 | — |
| M7 | Resilience and Fault Isolation | High | EXIT REVIEW | 2026-11-25 | — |
| M8 | Observability and Operational Intelligence | High | EXIT REVIEW | 2026-11-23 | — |
| M9 | Deployment and Infrastructure Evolution | High | EXIT REVIEW | 2026-11-23 | — |
| M10 | Security and Performance Hardening | Critical | PARTIAL (only load-capacity target remains owner-owned) | 2026-11-21 | — |
| M11 | Integration, Migration and Regression Testing | Critical | PARTIAL | 2026-11-21 | — |
| M12 | Documentation and Release Readiness | High | EXIT REVIEW | 2026-11-21 | — |

Release gate (per `milestones.md`): M0–M6 completed, M7–M10 mandatory requirements met, M11 green, M12 documented, no critical migration issue, learner functionality preserved, production deploy + rollback verified. **No Architecture Evolution release until then.**

## Release Closure Board (goals.md / milestones.md / implementation_plan.md, 2026-11-27)

The closure plan defines M0–M9 for release closure. This section maps those milestones to existing evidence and records closure work. The legacy M0–M12 board above remains as historical evidence; closure milestones below are the active gate for the next major release.

| Closure ID | Milestone | Status | Evidence / Notes | Outstanding |
|---|---|---|---|---|
| C-M0 | Security and Credential Remediation | EXIT REVIEW | `.env`/`.env.local` present locally but gitignored and untracked; no tracked secret files found via `git ls-files`; `.gitignore` covers env/client_secret/key/db/venv/cache patterns; `.env.example` placeholders only; `scripts/export_release_source.sh` has prohibited-path + secret-content scan and fail-closed dirty-tree behavior. Supplied archives `/home/jedidiah/ruach-lms.zip`, `/home/jedidiah/ruach-learning.zip` quarantined to `/home/jedidiah/archive_quarantine/` (both contained `.env` and `.venv`). Security report reconciled against current workspace facts. Owner confirmed on 2026-11-30 that the exposed credentials have been revoked. | External secret-store verification; CI secret-scan confirmation on approved commit. |
| C-M1 | Git and Release Artifact Integrity | EXIT REVIEW | Baseline was `745d053a0d1dab693e0902d86278d09a3ad0b1cf` (`main`); the approved closure source commit is `5da7b3d` (owner-approved on 2026-11-30). Concurrent multi-model AI work remains uncommitted and excluded from that release source. `scripts/export_release_source.sh` passed on a clean tree in `/tmp/opencode/release-export-test` (manifest + SHA-256 generated). Migration graph is single-headed in the approved source (`flask db heads` -> `p4q5r6s7t8u9`); the mixed working tree with the concurrent AI migration resolves to `q5r6s7t8u9v0` and is excluded. Version metadata reviewed: `app/version.py` still reports `APP_VERSION = "1.1.0"`; existing tags are `m5-complete`, `parallel-pathways-1.0.0`, `v1.1.0` and `v2.0`; no Architecture Evolution 1.0 tag exists. The draft release notes now record the pending version/tag decision. A fresh clean exporter run from the approved source produced `/tmp/opencode/ae10-approved-export/ruach-source-1.1.0-5da7b3d.tar.gz`; SHA-256 verified, and the extracted archive passed `compileall`, `release_metadata()` import (`1.1.0`) and `tests/test_architecture_boundaries.py` (14 passed). Owner approved the release intent, the closure source commit `5da7b3d` and the tag label **Architecture release 1.0** on 2026-11-30. Git refs cannot contain spaces, so the approved tag ref is `architecture-release-1.0`, with the exact label in the annotated tag message. Tag creation is deferred until C-M9 passes. Note (2026-12-01): the approved source `5da7b3d` predates the CI-required fixes `a384053` (lint) and `f9ee076` (Tailwind CSS asset refresh), so commit-specific CI cannot be green on `5da7b3d`. The owner should re-approve HEAD `f9ee076` (or a successor containing those fixes) as the closure source before export and tagging. Export verification on `f9ee076` (2026-12-01): `scripts/export_release_source.sh` passed prohibited-path and secret scans, and `ruff` plus scoped `mypy` (18 files) passed. A clean-tree export of `f59768b` (which adds the stale-test corrections) produced `ruach-source-1.1.0-f59768b.tar.gz` with SHA-256 `de506ed71e9050d9d4eb26b3992af40f63f0a92f0e78fd3d5814e615f0395049`; a docs-only commit after it does not change application code. | Remaining C-M9 gates; owner re-approval of the closure source at `f9ee076`; create the approved tag only after closure is evidenced. |
| C-M2 | ML Queue Lifecycle Corrections | EXIT REVIEW | Fixed `app/services/ml_jobs.py`: cancellation clears lease and persists terminal cancelled state; `finish_job` refuses terminal/lease-mismatch overwrites; stale recovery dead-letters exhausted attempts and requeues only when attempts remain; enqueue is idempotent on `(user_id, job_key)` with IntegrityError handling. Updated `app/models.py` MLBackgroundJob uniqueness to `uq_ml_job_user_key (user_id, job_key)`. Added migration `migrations/versions/n3o4p5q6r7s8_fix_ml_job_idempotency_scope.py` (SQLite rebuild fallback verified). Added `migrations/versions/p4q5r6s7t8u9_add_ml_job_correlation.py` for bounded request correlation on ML jobs (fresh upgrade, downgrade and re-upgrade verified on SQLite). Added regression tests in `tests/test_ml_jobs.py`. On the approved source archive, a fresh SQLite `flask db heads` returned `p4q5r6s7t8u9`, `flask db upgrade` reached that head, `flask db current` matched it and `flask db check` reported `No new upgrade operations detected` (SQLAlchemy FK PRAGMA warnings only). Migration-head tests now derive the head from the Alembic script directory instead of a stale hardcoded revision. | Full CI on approved commit; PostgreSQL migration verification; worker integration/deployment verification. |
| C-M3 | Deployment and Worker Operational Readiness | NOT STARTED | Existing `render.yaml` declares web, `ruach-ai-worker`, `ruach-ml-worker`, `ruach-scheduler`; all worker plans currently `free`. | Verify hosting plan support/cost, env var matrix, DB connection budget, deploy and heartbeat verification, independent AI/ML job processing evidence. Owner dependency. |
| C-M4 | Migration and Database Recovery Verification | NOT STARTED | Existing migration history includes `m2n3o4p5q6r7_add_ml_job_queue.py`; new idempotency-scope migration added. Prior status noted production at `m2n3o4p5q6r7`. Verified 2026-12-01 on clean release-source candidate `f9ee076`: `flask db heads` -> `p4q5r6s7t8u9` (single head); a fresh SQLite `flask db upgrade` reached that head; `flask db current` matched it; `flask db check` reported no new upgrade operations (SQLAlchemy foreign-key PRAGMA warnings only). | Reconcile production/head history, fresh PostgreSQL upgrade, production-equivalent upgrade, backup/restore drill, `/readyz` migration-state verification. Owner dependency. |
| C-M5 | Full Integration and Regression Verification | PARTIAL | Fixed cross-catalogue lesson resolution in `/lesson/<lesson_id>` and `POST /api/lessons/complete`; shared-foundation and ML pointers now resolve in the learner's scoped catalogue, and generic completion records the matching foundation/ML domain progress. `tests/regression` passes (9 tests, including a new foundation-progress assertion); targeted ML/operations/worker/migration set passes (43) and AI-gateway/worker-lifecycle set passes (17). Resolved 2026-12-01 with owner approval: that test encoded legacy 00-02 foundation gating, which `app/pathway_scope.py` explicitly forbids for AI/ML progress; it was retargeted to the AI-specialization module gate (completion returns the module project and the next module lesson is 403) and passes. The stale `Content-Security-Policy-Report-Only` expectation in `tests/test_security_hardening.py` was corrected to the enforced CSP header (`19 passed`); the enforcing change landed in `cd64067`, after the last green CI run `bf66780`. Skipped-test review complete: a source scan found only `pytest.importorskip('pandas', ...)` in `tests/test_ml_starter_references.py` and `@unittest.skipUnless(shutil.which('git'), ...)` in `tests/test_release_export.py`; both ran in the current environment (`9 passed`, 1 Starlette/httpx deprecation warning), so no skip is hiding an unexamined release check. AI/ML queue isolation now has symmetric coverage: the AI worker never claims ML jobs and the ML worker never claims AI jobs; `tests/test_ai_jobs.py` plus `tests/test_ml_jobs.py` pass (32 tests). | Commit-specific CI (3.12/3.13), browser E2E journeys. |
| C-M6 | Performance and Security Acceptance | NOT STARTED | Prior load report exists but not owner-approved as production benchmark. | Agreed thresholds, staging load test, security residual-risk decisions. Owner dependency. |
| C-M7 | Observability and Operations Closure | PARTIAL | Heartbeat/operations infrastructure exists per legacy M8 evidence. Added ML queue health/alerts to `app/services/operations.py` (depth, oldest age, stale running, dead-letter) and surfaced ML queue in admin operations template; `ML_STALE_LEASE_SECONDS` configured in worker/env/render. Closed the two code-closable gaps: ML jobs now carry a bounded `correlation_id` from `POST /api/ml-jobs/jobs` through queue record to worker log context (`app/workers/ml_worker.py`, migration `p4q5r6s7t8u9`); bounded 24h completion/failure/duration metrics for AI and ML queues are in the operations snapshot and admin dashboard. Covered by new tests in `tests/test_ml_jobs.py`, `tests/test_m5_operations.py` and `tests/test_worker_logging.py`; the related ML/operations/worker/AI-gateway test set passes. `docs/OPERATIONS_RUNBOOK.md` now documents unavailable-worker behaviour, stuck-job lease recovery and PostgreSQL connection-saturation response with the bounded pool settings. | Alert delivery/ownership and operational recovery drills remain owner-dependent. |
| C-M8 | Architecture Documentation and Technical Debt Review | PARTIAL | Reconciled architecture/deployment/release docs to current source declarations: ML queue/worker and ADR-021, ADR-020 marked historical, migration-head claims made environment-gated, and deployment claims qualified as declarations rather than live evidence. Operations runbook now covers ML queues, ML worker restart, bounded AI/ML job metrics and correlation-ID lookup. `docs/architecture/technical_debt.md` records role owners and release disposition. | Owner deployment evidence, named exit owners and final exit decisions; no status duplication outside this file. |
| C-M9 | Production Release and Owner Approval | PARTIAL | Owner confirmed credential revocation, approved closure source commit `5da7b3d`, and approved the tag label **Architecture release 1.0** with ref `architecture-release-1.0`. Tag creation is intentionally deferred until the remaining gates pass. | All remaining C-M0–C-M8 exit decisions; clean export of `5da7b3d`; verified production web/AI/ML/scheduler; final approval and tag creation. |

## Evidence index

| Milestone | Evidence already present | Outstanding |
|---|---|---|
| M0 | `docs/architecture/{current_architecture,module_inventory,dependency_map,database_ownership,workload_inventory,technical_debt}.md`, `CURRENT_ARCHITECTURE_AUDIT.md`, `M0_BASELINE_REPORT.md`, `M0_BASELINE_TEST_REPORT.md` | — |
| M1 | `app/core/{config,errors,exceptions,extensions,logging,responses,security,observability}.py`, slim `app/__init__.py`, `tests/test_architecture_boundaries.py` | Route/module decomposition in `app/routes/main.py` (~1.5k lines), `admin_portal.py`, `auth.py`, `lessons.py`, `projects.py`; no module-init test suite; ADR mapping |
| M2 | `app/domains/{identity,learning,ai_engineering,machine_learning,assessment,workspace}/service.py`, `DOMAIN_OWNERSHIP.md`, `docs/architecture/database_ownership.md`, boundary tests | `app/models.py` still monolithic (~67 models); cross-domain operations not fully funnelled through domain services; contract tests |
| M3 | `app/domains/ai_engineering/`, `app/domains/machine_learning/`, `app/execution/profiles.py`, `app/services/artifacts.py`, `app/services/experiment_tracking.py`, `M3_TEST_REPORT.md`, `M3_EXECUTION_ARCHITECTURE.md` | Cross-pathway dependency tests beyond static imports; ML workload execution still defined but not deployable |
| M4 | `app/workers/{base,ai_worker,job_registry,handlers,scheduler}.py`, `app/services/ai_jobs.py`, DB-backed queue with atomic leases, `M2_QUEUE_AND_DEPLOYMENT.md`, `tests/test_ai_jobs.py` | Redis/Celery/RQ decision ADR; per-job timeouts; job-level failure simulation; no broker migration (may be an accepted decision) |
| M5 | `app/ai/{gateway,routing,schemas,observability,exceptions}.py`, `app/ai/providers/`, AI worker + scheduler in `render.yaml`, `M5_PRODUCTION_READINESS.md`; ML isolation: `MLBackgroundJob`/`MLJobResult`, `app/services/ml_jobs.py`, `app/workers/ml_handlers.py`, `app/workers/ml_worker.py`, `/api/ml-jobs`, `ruach-ml-worker` in `render.yaml`, ADR-021, `tests/test_ml_jobs.py` (7 tests) | RAG/pgvector pipeline not wired to tutor; live ML worker deployment evidence |
| M6 | `app/services/judge.py` (network none, memory/CPU/pids/ulimits/read-only/no-new-privileges/cap-drop/tmpfs/--rm), `sandbox/{Dockerfile,runner.py}`, `app/workers/judge_worker.py`, `tests/test_sandbox_runner.py`, `tests/test_judge_worker_m3.py`, `M3_EXECUTION_ARCHITECTURE.md`; ADR-018 (worker↔core uses durable DB + lease tokens, no internal HTTP API), ADR-019 (judge host prerequisite), README command corrected | Live Docker enforcement/judge host still owner dependency — M6 exits only with live submission evidence |
| M7 | Provider fallback/circuit (`app/gemini.py`, `app/ai/gateway.py`, `tests/test_ai_fallback.py`), optional Redis fallback, `/readyz` DB gating; shared `app/workers/lifecycle.py` WorkerStop installed by AI worker, judge worker and scheduler (SIGTERM/SIGINT → bounded waits → `stopped` heartbeat); `tests/test_worker_lifecycle.py` (7 tests incl. duplicate-claim + stale-lease recovery and degraded heartbeat) | ML-unavailable scenario undefined; recovery procedures |
| M8 | `app/core/observability.py`, `app/ai/observability.py`, `app/services/operations.py`, `/api/admin/operations` JSON, `/admin/operations` HTML dashboard (template `admin/operations.html`, nav link in `templates/admin/base.html`), bounded AI/ML completion and duration metrics, `tests/test_m5_operations.py`, `tests/test_admin_portal.py` (34 tests) | Live deployment evidence; external alert delivery/ownership; owner architecture review |
| M9 | `render.yaml` web + AI/ML workers + scheduler, manual migration workflow, `docs/BACKUP_AND_RECOVERY.md`, `docs/OPERATIONS_RUNBOOK.md`, `DEPLOYMENT_ARCHITECTURE.md` | Live deployment/heartbeat evidence; hosting plan and resource approval; judge-host decision; owner review |
| M10 | `tests/test_security_hardening.py`, `app/core/security.py`, `app/services/security.py`, `app/rate_limit.py`, CI secret scan + export, `SECURITY_AND_RELEASE_AUDIT.md`, `docs/SECURITY_BOUNDARIES.md`, `scripts/benchmark_release.py`; `scripts/dependency_audit.sh` + CI pip-audit/npm audit report; ADR-018 (worker trust), ADR-022 (CSP residual risk accepted) | Load-capacity thresholds still failing (see `newgoals.md`); requires staging/K6 environment owner decision — not fixable in this workspace |
| M11 | CI matrix Python 3.12/3.13 + browser-ide (`ci.yml`); fresh chunked full suite on 2026-11-25: a=158, b=92, c=177, d=91+1 skipped, e=120, f=124 = **762 passed, 1 skipped**; migration graph test green after ML queue head; `tests/test_ml_jobs.py` 7 tests | Full-journey E2E; Neon-branch migration/restore drill; load result |
| M12 | `docs/architecture/` + `docs/architecture/adr_crosswalk.md` (maps ADR-001…020 to plan §18), `ARCHITECTURE_DECISIONS.md`, `docs/DEVELOPER_ONBOARDING.md`, `docs/ENVIRONMENT_CONFIGURATION.md`, `docs/TROUBLESHOOTING.md`, `docs/INTERFACE_CONTRACTS.md`, `docs/OPERATIONS_RUNBOOK.md`, `docs/RELEASE_PROCESS.md`, `docs/BACKUP_AND_RECOVERY.md`, `docs/releases/architecture-evolution-1.0.md` | Owner acceptance / final architecture review |

## Exit decisions

- **2026-11-30, owner (C-M0):** credentials exposed in the local environment
  files have been revoked. External secret-store verification and CI secret
  scanning on the approved commit remain open.
- **2026-11-30, owner (C-M1/C-M9):** release intent approved with closure source
  commit `5da7b3d` and the tag label **Architecture release 1.0**. Git refs
  cannot contain spaces, so the approved tag ref is `architecture-release-1.0`,
  with that label in the annotated tag message. Tag creation is deferred until
  C-M9 passes; concurrent multi-model AI work is excluded from the release
  source state.

## Competing legacy records

- `docs/RELEASE_STATUS_PARALLEL_PATHWAYS.md` — historical Parallel Pathways 1.0.0 board.
- `docs/releases/1.1.0.md` — historical 1.1.0 release notes and verification evidence.
- Root `M*_TEST_REPORT.md` files — implementation-era evidence for this architecture release; they use the pre-final numbering (e.g. `M3_EXECUTION_ARCHITECTURE.md` maps to M6 here).

## Release blockers (owner / environment, not code)

1. **M6** — deploy the judge worker on a container-capable host, run
   `flask judge-worker-health` + one real authoritative submission, then enable
   `JUDGE_SUBMISSIONS_ENABLED`.
2. **M10** — re-run load tests with agreed thresholds; prior results in
   `newgoals.md` show ~15% failures at 5k VU and p95 ~36.7s. Decide the CSP
   residual risk.
3. **M11** — full-journey browser E2E (CI covers IDE + continuity only) and a
   Neon-branch migration/restore drill (current evidence is SQLite).
4. **C-M7/C-M8** — verify `ruach-ml-worker` in production and decide whether
   external alert delivery/ownership is required beyond the admin snapshot and
   bounded job metrics.
5. **M1/M2** — incremental decomposition of `app/models.py` and the largest
   route modules remains tracked technical debt (`docs/architecture/technical_debt.md`);
   it is not a release blocker under the "adapt structure, don't move files for
   appearances" rule, but requires owner acceptance at exit review.
6. **C-M5** — resolved 2026-12-01: the stale foundations-gating test was
   retargeted to the AI-specialization module gate with owner approval, and the
   stale CSP test expectation was corrected. Commit-specific CI and browser E2E
   remain.
7. Remaining owner exit approvals for C-M0–C-M9. Tag label **Architecture
   release 1.0** and ref `architecture-release-1.0` are approved; tag creation
   waits for C-M9. The owner-approved source `5da7b3d` predates the CI fixes, so
   the closure source must be re-approved at `f9ee076` or its successor
   containing the stale-test corrections.
   `app/version.py` still reports `1.1.0` and no Architecture Evolution tag
   exists yet.

The engineering gaps known on 2026-11-25 were addressed then; CI run
`45616216643` was green (browser-ide + Python 3.12/3.13) at commit `bf66780`,
and production was migrated to `m2n3o4p5q6r7`. ML correlation and bounded
24-hour completion/failure/duration metrics were added on 2026-11-29, and the
cross-catalogue learner-regression fix was added on 2026-11-30; neither is
covered by that CI run. The approved closure source is `5da7b3d`; a fresh
SQLite upgrade/check on that archive is clean, while the mixed working tree
with concurrent multi-model AI work still fails `flask db check` and is
excluded. Production verification remains owner-gated.

## Fastest path to close (2026-12-01)

The remaining work is owner/environment-gated; the committed source is the code
candidate for closure. In dependency order:

1. **Re-approve the closure source.** `5da7b3d` predates the CI-required fixes
   `a384053`/`f9ee076`; re-approve `f9ee076` or its successor (including stale
   test corrections) so commit-specific CI can be green. (C-M1)
2. **Run commit-specific CI** (Python 3.12/3.13, browser-ide, secret scan) on the
   re-approved source and record the green run hash. (C-M0, C-M2, C-M5)
3. **Record the `test_learning_flows` decision** — legacy module-project gating
   versus the independent AI journey — without silently weakening the test. (C-M5)
4. **Export the re-approved source** with `scripts/export_release_source.sh`;
   verify the manifest, SHA-256, prohibited-path and secret scans. (C-M1, C-M9)
5. **PostgreSQL/Neon migration plus backup/restore drill**, then confirm
   `/readyz` reports `p4q5r6s7t8u9`. (C-M4)
6. **Deploy workers on approved hosting plans** and capture heartbeat plus live
   AI/ML job evidence. (C-M3, C-M7)
7. **Run the agreed staging load test** and record the security residual-risk
   decision. (C-M6)
8. **Final owner exit decisions** for C-M0–C-M8, then create the annotated tag
   `architecture-release-1.0` and publish. (C-M8, C-M9)
