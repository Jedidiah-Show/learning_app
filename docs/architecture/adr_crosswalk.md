# ADR crosswalk — Architecture Evolution 1.0

`implementation_plan.md` §18 recommends ADR-001…012. The repository's ADRs
(`ARCHITECTURE_DECISIONS.md`) were written iteratively and therefore carry
different numbers. This crosswalk maps the decisions to the recommended list
so a reviewer can verify coverage without renumbering published records.

| Recommended ADR | Existing record(s) | Status |
|---|---|---|
| ADR-001 Modular monolith | ADR-002 (domain ownership), ADR-001 (error hierarchy), `RUACH_2_ARCHITECTURE.md` | Covered |
| ADR-002 Domain boundaries and ownership | ADR-002, `DOMAIN_OWNERSHIP.md`, `docs/architecture/database_ownership.md` | Covered |
| ADR-003 AI/ML independence | ADR-003 (see `ARCHITECTURE_DECISIONS.md`), `app/domains/ai_engineering/`, `app/domains/machine_learning/` | Covered |
| ADR-004 Background framework selection | ADR-012 (one durable queue, not Celery) | Covered |
| ADR-005 AI worker architecture | ADR-012, `app/workers/ai_worker.py`, `app/workers/base.py`, `M2_QUEUE_AND_DEPLOYMENT.md` | Covered |
| ADR-006 ML worker architecture | ADR-021 (`ARCHITECTURE_DECISIONS.md`), `app/workers/ml_worker.py`, `render.yaml` (`ruach-ml-worker`) | Supersedes deferred ADR-020; implementation present, live deployment verification owner-dependent |
| ADR-007 Code execution isolation | ADR-015, ADR-016, ADR-019, `app/services/judge.py`, `M3_EXECUTION_ARCHITECTURE.md` | Covered |
| ADR-008 Database ownership strategy | `docs/architecture/database_ownership.md`, ADR-014 | Covered |
| ADR-009 Internal communication contracts | ADR-018 (worker↔core via DB + leases), `app/workers/lifecycle.py` | Covered |
| ADR-010 Observability strategy | ADR-013 (metadata-only telemetry), `app/core/observability.py`, `M5_PRODUCTION_READINESS.md` | Covered |
| ADR-011 Deployment process architecture | ADR-016, ADR-019, `DEPLOYMENT_ARCHITECTURE.md`, `render.yaml` | Covered |
| ADR-012 Future extraction criteria | `implementation_plan.md` §19, `docs/architecture/technical_debt.md` | Covered |

## ADR-020 — ML workload execution remains in-process (historical)

**Status:** Superseded by ADR-021; retained as the record of the earlier
deferred-isolation decision.
**Context:** At the time of the M0 audit, execution profiles for advanced ML
and GPU workloads were declared in `app/execution/profiles.py`, but no ML job
queue or worker existed. The web process performed synchronous ML experiment
work where learners requested it.
**Original decision:** Keep ML synchronous in that interim state rather than
declare a cosmetic worker or merge ML jobs into the AI queue.
**Supersession:** ADR-021 introduces `MLBackgroundJob`/`MLJobResult`,
domain-owned handlers, `app/workers/ml_worker.py` and the `ruach-ml-worker`
blueprint service. This ADR must not be cited as evidence that the current
source lacks an ML worker. Live deployment remains a separate release gate;
status is recorded only in `docs/RELEASE_STATUS.md`.
