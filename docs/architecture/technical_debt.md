# RUACH LMS — Technical Debt & Architectural Risks (M0 Audit)

**Date:** 2026-11-24  
**Last reviewed:** 2026-12-01
**Release:** Architecture Evolution 1.0  
**Baseline Commit:** `41d1d16`

---

## 1. Identified Architectural Debt & Risks

| Area | Debt / Risk | Release disposition | Owner (role) | Priority |
|---|---|---|---|---|
| **Oversized Route Modules** | `app/routes/main.py`, `admin_portal.py`, `auth.py`, `lessons.py` and `projects.py` remain large. | Accepted non-blocking debt; decompose incrementally by domain rather than moving files for appearances. | Backend maintainer / Architecture owner | Medium |
| **Monolithic Model File** | `app/models.py` still declares many models in one module. | Accepted non-blocking debt; preserve table contracts during any future split. | Backend maintainer / Architecture owner | Medium |
| **Interactive Tutor Blocking** | Synchronous Gunicorn threads can block during provider generation. | Covered by bounded request deadlines and fallback; async tutor work is a future enhancement, not a closure blocker. | AI domain owner | Medium |
| **Judge Host Separation** | Web keeps `JUDGE_SUBMISSIONS_ENABLED=false` until a container-capable host is verified. | Owner gate for live judged submissions; browser fallback remains available. | Operations owner / Security owner | Critical for closure |
| **Queue Broker Transition** | AI and ML use separate database-backed durable queues, not Redis/Celery. | Accepted architecture under ADR-012/ADR-021; revisit only with load evidence. | Backend maintainer | Low |
| **RAG Pipeline Wiring** | RAG configuration models exist, but the live pgvector ingestion/retrieval path is not wired to the tutor. | Accepted non-blocking debt. | AI domain owner | Medium |
| **Reviewer Web UI** | Review decisions are available through the authenticated API but lack a dedicated admin UI. | Accepted non-blocking debt. | Product owner / Backend maintainer | Low |
| **ML Live Deployment** | ML queue, worker and heartbeat code are declared in source, but no production heartbeat or independent job-processing evidence exists. | Owner gate recorded in `docs/RELEASE_STATUS.md`; not a code defect. | Operations owner / Hosting owner | Critical for closure |
| **Migration Drift in Concurrent Work** | The current uncommitted working tree fails `flask db check`; concurrent multi-model source is not part of the approved release commit. | Resolve or exclude before committing the approved source; export must be clean. | Backend maintainer | Critical for closure |
| **Alert Delivery and Recovery Drills** | In-process and admin alerts exist; external delivery, named ownership and rehearsed recovery are not evidenced. | Use `docs/OPERATIONS_RUNBOOK.md`; decisions remain owner gates. | Operations owner | High |
| **Performance Thresholds** | The prior load result is not an approved production benchmark. | Agree thresholds and run a staging test before release acceptance. | Performance owner / Engineering | Critical for closure |
| **Lesson Page Project CTA vs Completion Pointer** | `course_progress()` prepends legacy 00-02 modules via `_journey_with_foundation`, while the completion payload walks the AI-specialization journey. On the last lesson of an AI module the server-rendered CTA can show "Next lesson locked" instead of the module-project link, although the completion response/JS redirects correctly. | Accepted non-blocking UX inconsistency for this release; the module-project gate itself is enforced (next module lesson returns 403) and is covered by `tests/test_learning_flows.py`. Revisit pointer alignment in a follow-up. | Backend maintainer | Low |

---

## 2. Risk Mitigation Strategy

1. **Protect Working Functionality:** Never perform an all-at-once rewrite of `app/models.py` or large route files without existing regression tests passing.
2. **Defensive Fallbacks:** Maintain the fail-closed and graceful degradation policies already verified (e.g. Pyodide in-browser fallback when judge worker is disabled; in-memory cache when Redis is offline).
3. **Manual Migration Discipline:** Keep production DDL operations strictly serialized through the manual GitHub Actions workflow with mandatory database snapshots (`BACKUP_TAKEN`).
4. **Ownership Discipline:** The "Owner" column records the accountable role.
   The named individual for each owner-dependent closure gate must be recorded
   in `docs/RELEASE_STATUS.md` at exit review; a role does not imply that an
   external action has been completed.
