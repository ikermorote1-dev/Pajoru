"""Nexus Control Center (System 11): status, data freshness, model health, jobs, audit, usage."""

from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus import __version__
from nexus.core.cache import ANALYTICS_CACHE
from nexus.core.timeutil import DAY_MS, HOUR_MS, iso, now_ms, resolution_ms
from nexus.db.models import ApiUsage, AuditLog, ErrorEvent, IngestionRun, Job, ModelHealth, Series, User
from nexus.jobs.worker import active_workers

STARTED_AT = time.time()
log = logging.getLogger(__name__)


def record_model_health(s: Session, key: str, method_id: str, status: str, details: dict[str, Any]) -> None:
    """Best-effort bookkeeping in its own short transaction.

    Analytics run inside read-mostly sessions (sometimes long ones, e.g. an investigation); writing
    model health through them would hold SQLite's single writer lock for the whole run.
    """
    try:
        with Session(bind=s.get_bind()) as hs:
            row = hs.get(ModelHealth, key)
            if row is None:
                hs.add(ModelHealth(key=key, method_id=method_id, status=status, details=details))
            else:
                row.status, row.details, row.last_fit_at = status, details, now_ms()
            hs.commit()
    except Exception:
        log.warning("could not record model health for %s", key, exc_info=True)


def status(services: Any) -> dict[str, Any]:
    db_ok = services.db.ping()
    redis: dict[str, Any] = {"configured": bool(services.settings.redis_url)}
    if services.settings.redis_url and hasattr(services.limiter, "ping"):
        redis["ok"] = bool(services.limiter.ping())
    workers = active_workers(services) if db_ok else []
    jobs = services.queue.stats() if db_ok else {}
    checks = {
        "database": db_ok,
        "workers": len(workers) > 0,
        "redis": redis.get("ok", True),
        "job_backlog": jobs.get("queued", 0) < 1000,
    }
    return {
        "status": "ok" if all(checks.values()) else ("degraded" if db_ok else "down"),
        "checks": checks,
        "version": __version__,
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "database": {
            "ok": db_ok,
            "dialect": services.db.dialect,
            "timescaledb": services.db.has_timescale() if db_ok else False,
        },
        "redis": redis,
        "workers": [
            {
                "id": w.worker_id,
                "hostname": w.hostname,
                "last_seen_at": w.last_seen_at,
                "jobs_done": w.jobs_done,
                "current_job": w.current_job_id,
            }
            for w in workers
        ],
        "jobs": jobs,
        "cache": ANALYTICS_CACHE.stats(),
        "llm_providers": services.settings.llm_providers,
    }


def data_sources(s: Session) -> list[dict[str, Any]]:
    out = []
    t = now_ms()
    for row in s.scalars(select(Series).order_by(Series.provider, Series.symbol)):
        last_run = s.scalar(
            select(IngestionRun)
            .where(IngestionRun.series_id == row.id)
            .order_by(IngestionRun.started_at.desc())
            .limit(1)
        )
        if row.synthetic or row.provider == "upload":
            freshness = "static"
        elif row.last_ts is None:
            freshness = "empty"
        else:
            step = resolution_ms(row.resolution) if row.kind == "ohlcv" else 8 * HOUR_MS
            lag = t - row.last_ts
            freshness = "fresh" if lag <= max(2 * DAY_MS, 3 * step) else ("stale" if lag <= 14 * DAY_MS else "outdated")
        out.append(
            {
                "series_id": row.id,
                "key": row.key,
                "provider": row.provider,
                "symbol": row.symbol,
                "kind": row.kind,
                "resolution": row.resolution,
                "rows": row.row_count,
                "last": iso(row.last_ts) if row.last_ts else None,
                "freshness": freshness,
                "quality_score": (row.quality or {}).get("score"),
                "synthetic": row.synthetic,
                "last_ingestion": None
                if last_run is None
                else {
                    "status": last_run.status,
                    "finished_at": last_run.finished_at,
                    "rows_written": last_run.rows_written,
                    "checksums_verified": sum(1 for x in (last_run.sources or []) if x.get("checksum_verified")),
                    "sources": len(last_run.sources or []),
                    "error": last_run.error,
                },
            }
        )
    return out


def model_health(s: Session) -> list[dict[str, Any]]:
    rows = s.scalars(select(ModelHealth).order_by(ModelHealth.last_fit_at.desc()).limit(500))
    return [
        {"key": r.key, "method_id": r.method_id, "status": r.status, "last_fit_at": r.last_fit_at, "details": r.details}
        for r in rows
    ]


def jobs(s: Session, *, status_filter: str | None, limit: int) -> list[dict[str, Any]]:
    stmt = select(Job).order_by(Job.created_at.desc()).limit(min(limit, 500))
    if status_filter:
        stmt = stmt.where(Job.status == status_filter)
    return [
        {
            "id": j.id,
            "type": j.type,
            "status": j.status,
            "progress": j.progress,
            "attempts": j.attempts,
            "owner_id": j.owner_id,
            "created_at": j.created_at,
            "started_at": j.started_at,
            "finished_at": j.finished_at,
            "message": j.message,
            "error": (j.error or "").split("\n", 1)[0] or None,
            "duration_ms": (j.finished_at - j.started_at) if j.finished_at and j.started_at else None,
        }
        for j in s.scalars(stmt)
    ]


def retry_job(s: Session, job_id: str) -> bool:
    job = s.get(Job, job_id)
    if job is None or job.status not in ("failed", "cancelled"):
        return False
    job.status, job.run_after, job.error, job.finished_at, job.attempts = "queued", now_ms(), None, None, 0
    return True


def audit(s: Session, *, principal_id: str | None, limit: int) -> list[dict[str, Any]]:
    stmt = select(AuditLog).order_by(AuditLog.ts.desc()).limit(min(limit, 1000))
    if principal_id:
        stmt = stmt.where(AuditLog.principal_id == principal_id)
    return [
        {
            "id": a.id,
            "ts": a.ts,
            "principal_id": a.principal_id,
            "principal_type": a.principal_type,
            "action": a.action,
            "status_code": a.status_code,
            "request_id": a.request_id,
            "ip_hash": a.ip_hash,
        }
        for a in s.scalars(stmt)
    ]


def errors(s: Session, *, include_resolved: bool) -> list[dict[str, Any]]:
    stmt = select(ErrorEvent).order_by(ErrorEvent.last_seen.desc())
    if not include_resolved:
        stmt = stmt.where(ErrorEvent.resolved.is_(False))
    return [
        {
            "fingerprint": e.fingerprint,
            "type": e.exc_type,
            "message": e.message,
            "location": e.location,
            "count": e.count,
            "first_seen": e.first_seen,
            "last_seen": e.last_seen,
            "resolved": e.resolved,
            "sample": e.sample,
        }
        for e in s.scalars(stmt.limit(200))
    ]


def usage(s: Session, *, hours: int) -> dict[str, Any]:
    since = now_ms() - hours * HOUR_MS
    rows = s.execute(
        select(ApiUsage.route, ApiUsage.method, ApiUsage.status_code, ApiUsage.duration_ms, ApiUsage.api_key_id).where(
            ApiUsage.ts >= since
        )
    ).all()
    by_route: dict[tuple[str, str], list[float]] = {}
    statuses: dict[str, int] = {}
    keys: dict[str, int] = {}
    for route, method, code, dur, key_id in rows:
        by_route.setdefault((method, route), []).append(float(dur))
        bucket = f"{int(code) // 100}xx"
        statuses[bucket] = statuses.get(bucket, 0) + 1
        if key_id:
            keys[key_id] = keys.get(key_id, 0) + 1
    routes: list[dict[str, Any]] = [
        {
            "method": m,
            "route": r,
            "requests": len(d),
            "p50_ms": float(np.percentile(d, 50)),
            "p95_ms": float(np.percentile(d, 95)),
            "max_ms": float(max(d)),
        }
        for (m, r), d in by_route.items()
    ]
    routes.sort(key=lambda x: -len(by_route[(x["method"], x["route"])]))
    return {
        "window_hours": hours,
        "requests": len(rows),
        "status_classes": statuses,
        "routes": routes[:100],
        "api_keys": [{"api_key_id": k, "requests": n} for k, n in sorted(keys.items(), key=lambda kv: -kv[1])],
    }


def users(s: Session) -> list[dict[str, Any]]:
    counts = dict(s.execute(select(Job.owner_id, func.count()).group_by(Job.owner_id)).all())
    return [
        {
            "id": u.id,
            "email": u.email,
            "display_name": u.display_name,
            "role": u.role,
            "is_active": u.is_active,
            "created_at": u.created_at,
            "jobs": int(counts.get(u.id, 0)),
        }
        for u in s.scalars(select(User).order_by(User.created_at))
    ]
