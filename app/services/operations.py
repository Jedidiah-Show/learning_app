"""M5 operational telemetry shared by the web app and workers.

This module deliberately reuses existing infrastructure: the database-backed
job queue, judge-worker heartbeat, AI usage table and artifact metadata. It
adds one small generic heartbeat table for processes that had no dedicated
health row, then presents a single secret-free snapshot for administrators.

No broker, external metrics service or second queue is introduced here. Alert
conditions are evaluated in-process; delivery remains a deployment concern.
"""

from __future__ import annotations

import json
import os
import re
import socket
from datetime import datetime, timedelta, timezone

from flask import current_app, has_app_context

from app import db
from app.models import (
    AIBackgroundJob, MLBackgroundJob, ProjectArtifact, ServiceHeartbeat, Submission, utcnow,
)

SERVICE_NAME_PATTERN = re.compile(r'^[a-z][a-z0-9-]{1,38}$')
HEARTBEAT_STATUSES = frozenset({'starting', 'online', 'degraded', 'error', 'stopped'})
DEFAULT_STALE_SECONDS = 300
DEFAULT_QUEUE_ALERT_DEPTH = 50
DEFAULT_QUEUE_ALERT_AGE_SECONDS = 600
DEFAULT_JOB_METRIC_WINDOW_HOURS = 24
MAX_JOB_METRIC_SAMPLE = 500


class OperationsError(ValueError):
    """Raised for invalid heartbeat metadata."""


def _config_int(name: str, default: int) -> int:
    raw = None
    if has_app_context():
        raw = current_app.config.get(name)
    if raw is None:
        raw = os.environ.get(name)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _instance_id() -> str:
    return os.environ.get('WORKER_INSTANCE_ID') or f'{socket.gethostname()}:{os.getpid()}'


def _as_utc(value):
    """Normalise SQLite's naive datetimes before computing ages."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse_iso_utc(value):
    """Parse a heartbeat timestamp into an aware UTC datetime, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def record_heartbeat(
    service: str,
    *,
    status: str = 'online',
    detail: dict | None = None,
    instance_id: str | None = None,
):
    """Upsert one worker availability row and return its public payload.

    Metadata is limited to short operational scalars. Learner data, prompts,
    credentials and secrets must never be passed in ``detail``.
    """
    if not isinstance(service, str) or not SERVICE_NAME_PATTERN.fullmatch(service):
        raise OperationsError('service must be a lowercase slug of 2-39 characters')
    if status not in HEARTBEAT_STATUSES:
        raise OperationsError(f'status must be one of {sorted(HEARTBEAT_STATUSES)}')
    if detail is not None and not isinstance(detail, dict):
        raise OperationsError('detail must be a JSON-compatible object')
    now = utcnow()
    instance = (instance_id or _instance_id())[:120]
    heartbeat = db.session.get(ServiceHeartbeat, service)
    if heartbeat is None:
        heartbeat = ServiceHeartbeat(
            service=service, instance_id=instance,
            status=status, started_at=now,
        )
        db.session.add(heartbeat)
    heartbeat.instance_id = instance
    heartbeat.status = status
    heartbeat.detail_json = json.dumps(detail or {}, ensure_ascii=False, default=str)[:8000]
    heartbeat.last_seen_at = now
    db.session.commit()
    return heartbeat_to_dict(heartbeat)


def heartbeat_to_dict(heartbeat, *, stale_after_seconds=None, now=None) -> dict:
    now = now or utcnow()
    stale_after = stale_after_seconds or _config_int('HEARTBEAT_STALE_SECONDS', DEFAULT_STALE_SECONDS)
    age = (now - _as_utc(heartbeat.last_seen_at)).total_seconds()
    return {
        'service': heartbeat.service,
        'instance_id': heartbeat.instance_id,
        'status': heartbeat.status,
        'detail': heartbeat.get_detail(),
        'started_at': heartbeat.started_at.isoformat(),
        'last_seen_at': heartbeat.last_seen_at.isoformat(),
        'age_seconds': max(0, int(age)),
        'stale': age > stale_after,
    }


def heartbeats(*, stale_after_seconds=None) -> list[dict]:
    stale_after = stale_after_seconds or _config_int('HEARTBEAT_STALE_SECONDS', DEFAULT_STALE_SECONDS)
    now = utcnow()
    rows = ServiceHeartbeat.query.order_by(ServiceHeartbeat.service).all()
    return [
        heartbeat_to_dict(row, stale_after_seconds=stale_after, now=now)
        for row in rows
    ]


def ai_queue_health(*, stale_seconds=None) -> dict:
    stale_seconds = stale_seconds or _config_int('AI_STALE_LEASE_SECONDS', 600)
    now = utcnow()
    rows = db.session.query(
        AIBackgroundJob.status, db.func.count(AIBackgroundJob.id)
    ).group_by(AIBackgroundJob.status).all()
    counts = {status: int(count) for status, count in rows}
    oldest_queued = db.session.query(
        db.func.min(AIBackgroundJob.available_at)
    ).filter(AIBackgroundJob.status == 'queued').scalar()
    stale_running = AIBackgroundJob.query.filter(
        AIBackgroundJob.status == 'running',
        AIBackgroundJob.locked_at.isnot(None),
        AIBackgroundJob.locked_at < now - timedelta(seconds=stale_seconds),
    ).count()
    return {
        'queued': counts.get('queued', 0),
        'running': counts.get('running', 0),
        'succeeded': counts.get('succeeded', 0),
        'failed': counts.get('failed', 0),
        'dead_letter': counts.get('dead_letter', 0),
        'cancelled': counts.get('cancelled', 0),
        'stale_running': stale_running,
        'oldest_queued_age_seconds': (
            max(0, int((now - _as_utc(oldest_queued)).total_seconds()))
            if oldest_queued is not None else 0
        ),
    }


def ml_queue_health(*, stale_seconds=None) -> dict:
    stale_seconds = stale_seconds or _config_int('ML_STALE_LEASE_SECONDS', _config_int('AI_STALE_LEASE_SECONDS', 600))
    now = utcnow()
    rows = db.session.query(
        MLBackgroundJob.status, db.func.count(MLBackgroundJob.id)
    ).group_by(MLBackgroundJob.status).all()
    counts = {status: int(count) for status, count in rows}
    oldest_queued = db.session.query(
        db.func.min(MLBackgroundJob.available_at)
    ).filter(MLBackgroundJob.status == 'queued').scalar()
    stale_running = MLBackgroundJob.query.filter(
        MLBackgroundJob.status == 'running',
        MLBackgroundJob.locked_at.isnot(None),
        MLBackgroundJob.locked_at < now - timedelta(seconds=stale_seconds),
    ).count()
    return {
        'queued': counts.get('queued', 0),
        'running': counts.get('running', 0),
        'succeeded': counts.get('succeeded', 0),
        'failed': counts.get('failed', 0),
        'dead_letter': counts.get('dead_letter', 0),
        'cancelled': counts.get('cancelled', 0),
        'stale_running': stale_running,
        'oldest_queued_age_seconds': (
            max(0, int((now - _as_utc(oldest_queued)).total_seconds()))
            if oldest_queued is not None else 0
        ),
    }


def judge_queue_health() -> dict:
    pending = Submission.query.filter_by(verdict='PENDING').count()
    running = Submission.query.filter_by(verdict='RUNNING').count()
    return {'pending': pending, 'running': running}


def job_metrics(model, *, window_hours=None, sample_limit=MAX_JOB_METRIC_SAMPLE) -> dict:
    """Bounded completion, failure and duration statistics for one job queue.

    Durations are derived from already-persisted ``started_at`` and
    ``completed_at`` values. No new telemetry table, broker or external metrics
    service is introduced, and a bounded sample keeps the admin snapshot cheap.
    """
    window = window_hours or _config_int('JOB_METRIC_WINDOW_HOURS', DEFAULT_JOB_METRIC_WINDOW_HOURS)
    cutoff = utcnow() - timedelta(hours=max(1, window))
    rows = (
        model.query
        .filter(model.completed_at.isnot(None), model.completed_at >= cutoff)
        .order_by(model.completed_at.desc())
        .limit(max(1, sample_limit))
        .all()
    )
    counts = {'succeeded': 0, 'failed': 0, 'dead_letter': 0, 'cancelled': 0}
    durations_ms = []
    for row in rows:
        if row.status in counts:
            counts[row.status] += 1
        if row.started_at is not None and row.completed_at is not None:
            elapsed = (_as_utc(row.completed_at) - _as_utc(row.started_at)).total_seconds()
            if elapsed >= 0:
                durations_ms.append(round(elapsed * 1000, 2))
    return {
        'window_hours': window,
        'sample_size': len(rows),
        'sample_limit': sample_limit,
        'completed': len(rows),
        **counts,
        'failure_count': counts['failed'] + counts['dead_letter'],
        'duration_sample_size': len(durations_ms),
        'average_duration_ms': (
            round(sum(durations_ms) / len(durations_ms), 2) if durations_ms else 0.0
        ),
        'max_duration_ms': max(durations_ms) if durations_ms else 0.0,
    }


def storage_usage() -> dict:
    count, total_bytes = db.session.query(
        db.func.count(ProjectArtifact.id),
        db.func.coalesce(db.func.sum(ProjectArtifact.size_bytes), 0),
    ).one()
    return {
        'artifact_count': int(count or 0),
        'total_bytes': int(total_bytes or 0),
    }


def evaluate_alerts(snapshot: dict) -> list[dict]:
    """Derive alert conditions from a snapshot; never contact external systems."""
    alerts = []
    database = snapshot['database']
    if not database.get('ok'):
        alerts.append({
            'severity': 'critical', 'code': 'database_unavailable',
            'message': 'Database readiness check failed.',
        })
    elif not database.get('migration_current', True):
        alerts.append({
            'severity': 'critical', 'code': 'migration_behind',
            'message': 'Database migration revision is behind the application head.',
        })

    for heartbeat in snapshot['workers']['services']:
        if heartbeat['stale']:
            alerts.append({
                'severity': 'warning', 'code': 'worker_stale',
                'message': f"Worker {heartbeat['service']} has not reported recently.",
            })
        elif heartbeat['status'] in {'error', 'degraded', 'stopped'}:
            alerts.append({
                'severity': 'warning', 'code': 'worker_unhealthy',
                'message': f"Worker {heartbeat['service']} reported {heartbeat['status']}.",
            })

    queue = snapshot['queues']['ai']
    depth_limit = _config_int('AI_QUEUE_ALERT_DEPTH', DEFAULT_QUEUE_ALERT_DEPTH)
    age_limit = _config_int(
        'AI_QUEUE_ALERT_AGE_SECONDS', DEFAULT_QUEUE_ALERT_AGE_SECONDS
    )
    if queue['queued'] >= depth_limit:
        alerts.append({
            'severity': 'warning', 'code': 'ai_queue_backlog',
            'message': f"AI queue depth is {queue['queued']}.",
        })
    if queue['oldest_queued_age_seconds'] >= age_limit:
        alerts.append({
            'severity': 'warning', 'code': 'ai_queue_oldest_pending',
            'message': 'Oldest queued AI job has waited too long.',
        })
    if queue['stale_running']:
        alerts.append({
            'severity': 'warning', 'code': 'ai_lease_stale',
            'message': f"{queue['stale_running']} AI jobs have stale leases.",
        })

    # The judge worker owns a dedicated heartbeat table, so a dead judge never
    # appears in the generic ServiceHeartbeat rows above. Derive its health
    # from the already-present snapshot (no new columns or external polling).
    judge = (snapshot.get('workers') or {}).get('judge') or {}
    judge_worker = judge.get('worker') or {}
    stale_after = _config_int('HEARTBEAT_STALE_SECONDS', DEFAULT_STALE_SECONDS)
    judge_last_seen = _parse_iso_utc(judge_worker.get('last_seen_at'))
    if judge_worker and judge_last_seen is None:
        alerts.append({
            'severity': 'warning', 'code': 'judge_heartbeat_invalid',
            'message': 'Judge worker heartbeat has no usable timestamp.',
        })
    elif judge_last_seen is not None:
        age = (utcnow() - judge_last_seen).total_seconds()
        if age > stale_after:
            alerts.append({
                'severity': 'warning', 'code': 'judge_worker_stale',
                'message': (
                    f"Judge worker has not reported for {max(0, int(age))} seconds."
                ),
            })
        if judge_worker.get('status') in {'error', 'degraded', 'stopped'}:
            alerts.append({
                'severity': 'warning', 'code': 'judge_worker_unhealthy',
                'message': f"Judge worker reported {judge_worker['status']}.",
            })
    if judge.get('stale'):
        alerts.append({
            'severity': 'warning', 'code': 'judge_submissions_stale',
            'message': f"{judge['stale']} judge submissions have stale leases.",
        })

    judge_queue = (snapshot.get('queues') or {}).get('judge') or {}
    if judge_queue.get('pending', 0) >= depth_limit:
        alerts.append({
            'severity': 'warning', 'code': 'judge_queue_backlog',
            'message': f"Judge queue depth is {judge_queue['pending']}.",
        })
    if queue.get('dead_letter', 0):
        alerts.append({
            'severity': 'warning', 'code': 'ai_job_dead_letter',
            'message': f"{queue['dead_letter']} AI jobs reached the dead letter queue.",
        })

    ml_queue = (snapshot.get('queues') or {}).get('ml') or {}
    if ml_queue.get('queued', 0) >= depth_limit:
        alerts.append({
            'severity': 'warning', 'code': 'ml_queue_backlog',
            'message': f"ML queue depth is {ml_queue['queued']}.",
        })
    if ml_queue.get('oldest_queued_age_seconds', 0) >= age_limit:
        alerts.append({
            'severity': 'warning', 'code': 'ml_queue_oldest_pending',
            'message': 'Oldest queued ML job has waited too long.',
        })
    if ml_queue.get('stale_running', 0):
        alerts.append({
            'severity': 'warning', 'code': 'ml_lease_stale',
            'message': f"{ml_queue['stale_running']} ML jobs have stale leases.",
        })
    if ml_queue.get('dead_letter', 0):
        alerts.append({
            'severity': 'warning', 'code': 'ml_job_dead_letter',
            'message': f"{ml_queue['dead_letter']} ML jobs reached the dead letter queue.",
        })
    return alerts


def operations_snapshot(app=None) -> dict:
    """Return a secret-free operational snapshot for an administrator."""
    from app.ai.observability import usage_summary
    from app.ai_cache import cache_stats
    from app.core.observability import request_metrics
    from app.integrations import database_status
    from app.services.judge_worker import get_worker_health
    from app.version import release_metadata

    context = app.app_context() if app is not None and not has_app_context() else None
    if context:
        context.push()
    try:
        database = database_status()
        judge = get_worker_health(app or current_app._get_current_object())
        snapshot = {
            'generated_at': utcnow().isoformat(),
            'release': release_metadata(),
            'database': database,
            'requests': request_metrics(),
            'queues': {
                'ai': ai_queue_health(),
                'ml': ml_queue_health(),
                'judge': judge_queue_health(),
            },
            'job_metrics': {
                'ai': job_metrics(AIBackgroundJob),
                'ml': job_metrics(MLBackgroundJob),
            },
            'workers': {
                'services': heartbeats(),
                'judge': judge,
            },
            'ai_usage_24h': usage_summary(days=1),
            'cache': cache_stats(),
            'storage': storage_usage(),
        }
        snapshot['alerts'] = evaluate_alerts(snapshot)
        return snapshot
    finally:
        if context:
            context.pop()


__all__ = [
    'OperationsError', 'evaluate_alerts', 'heartbeats', 'job_metrics',
    'operations_snapshot', 'record_heartbeat',
]
