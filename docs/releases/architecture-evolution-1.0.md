# RUACH LMS — Architecture Evolution 1.0 (release notes draft)

**Status:** In progress. Not released until `docs/RELEASE_STATUS.md` records
the Architecture Evolution 1.0 closure exit decisions and the release gate
passes.

**Prior release:** 1.1.0 (Learning Intelligence & Engineering Excellence).
This release changes structure and operations, not curriculum features. The
learner experience must remain unchanged except for reliability, responsiveness
and progress integrity.

**Release identity:** Owner-approved tag label: **Architecture release 1.0**.
`app/version.py` still reports `APP_VERSION = "1.1.0"`, and no Architecture
Evolution tag exists yet; the existing tags are `m5-complete`,
`parallel-pathways-1.0.0`, `v1.1.0` and `v2.0`. Git refs cannot contain spaces,
so the tag must use a normalised ref (proposed `architecture-release-1.0`) with
that label in the annotated tag message. The owner-approved closure source was
`5da7b3d`; concurrent multi-model AI work is excluded. Because `5da7b3d`
predates the CI-required lint and Tailwind fixes in `a384053`/`f9ee076`, the
closure source must be re-approved at `f9ee076` or its successor before export
and tagging (see `docs/RELEASE_STATUS.md`). Tag creation is deferred until C-M9
passes, and any version bump must be recorded in `docs/RELEASE_STATUS.md` before
publication. This draft does not claim release
completion.

## What this release establishes

- **Modular monolith** with `app/core/` (config, security, errors, logging,
  responses, observability), domain services in `app/domains/`, and blueprints
  that stay on the HTTP surface.
- **Domain ownership** for identity, learning, AI Engineering, Machine Learning,
  assessment and workspace, enforced by `tests/test_architecture_boundaries.py`.
- **Independent workloads** with one durable queue per domain (no second
  broker), standalone AI, ML and scheduler processes declared in
  `render.yaml`, and a separately executed judge worker with server-selected
  execution profiles. Live deployment of each declared process is a release
  verification gate, not implied by the blueprint.
- **Observability** through JSON logs with `X-Request-ID`, slow-query telemetry,
  health/readiness/version endpoints, service heartbeats and an admin operations
  snapshot.
- **Operational governance**: manual backup-gated migrations, backup/restore
  scripts and runbooks, release export checks and CI Python/browser matrices.

## Known constraints

- Judge submissions stay disabled until a container-capable host is deployed
  and verified (ADR-016/019). Browser-only practice keeps working.
- The ML queue, handlers, worker and `ruach-ml-worker` blueprint service are
  implemented (ADR-021, superseding ADR-020), but live worker deployment,
  hosting-plan approval and independent job-processing evidence remain
  owner-dependent.
- `app/models.py` and several route modules remain large; incremental
  decomposition is tracked in `docs/architecture/technical_debt.md`.
- Live model-backed tutor evaluation needs provider credits; structural
  evaluation gates pass in CI.

## Migration and deployment

- Single Alembic head is mandatory (`flask db heads`); production DDL runs only
  through the guarded manual workflow with verified backups. The approved head
  is recorded in `docs/RELEASE_STATUS.md` only after the release commit and
  direct-Neon check are verified; do not infer it from an uncommitted workspace.
- `/readyz` must report `migration_current: true` and no missing tables/columns.
- Rollback: see `docs/RELEASE_PROCESS.md` and `docs/BACKUP_AND_RECOVERY.md`.

## Documentation map

Start with `docs/DEVELOPER_ONBOARDING.md`, then
`docs/architecture/{current_architecture,module_inventory,dependency_map,database_ownership,workload_inventory,technical_debt}.md`,
`ARCHITECTURE_DECISIONS.md`, `docs/architecture/adr_crosswalk.md`,
`docs/INTERFACE_CONTRACTS.md`, `docs/ENVIRONMENT_CONFIGURATION.md`,
`docs/TROUBLESHOOTING.md`, `docs/OPERATIONS_RUNBOOK.md`.
