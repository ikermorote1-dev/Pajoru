"""F-2 acceptance: the status endpoint reports each dependency accurately when it is stopped.

Redis and the database are "stopped" by pointing the settings at a closed local port, which is what a
crashed or unreachable service looks like to the API. The worker check uses real heartbeats.
"""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from nexus.api.app import create_app
from nexus.api.ratelimit import RedisRateLimiter
from nexus.core.timeutil import now_ms
from nexus.db.models import WorkerHeartbeat
from nexus.jobs.worker import Worker
from nexus.services import Services

from ..conftest import REDIS_URL, make_settings

CLOSED_PORT_REDIS = "redis://127.0.0.1:1/0"
CLOSED_PORT_POSTGRES = "postgresql://nexus:unused@127.0.0.1:1/nexus"


def _status(client: TestClient) -> dict[str, object]:
    resp = client.get("/api/v1/control/status")
    assert resp.status_code == 200, resp.text
    body: dict[str, object] = resp.json()
    return body


def test_redis_down_is_reported_and_requests_are_still_served(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, redis_url=CLOSED_PORT_REDIS, public_read=True)
    services = Services.create(settings)
    try:
        with TestClient(create_app(settings, services)) as client:
            body = _status(client)
            assert body["redis"] == {"configured": True, "ok": False}
            assert body["checks"]["redis"] is False  # type: ignore[index]
            assert body["status"] == "degraded"
            # The limiter falls back to a per-process bucket, so the API keeps answering.
            assert client.get("/api/v1/health").status_code == 200
    finally:
        services.close()


def test_redis_up_is_reported(tmp_path: Path) -> None:
    if not REDIS_URL:
        pytest.skip("NEXUS_TEST_REDIS_URL not set")
    settings = make_settings(tmp_path, redis_url=REDIS_URL, public_read=True)
    services = Services.create(settings)
    try:
        with TestClient(create_app(settings, services)) as client:
            body = _status(client)
            assert body["redis"] == {"configured": True, "ok": True}
            assert body["checks"]["redis"] is True  # type: ignore[index]
    finally:
        services.close()


def test_redis_bucket_is_shared_between_processes() -> None:
    """Two limiter instances (two API processes) draw from one atomic bucket in Redis."""
    if not REDIS_URL:
        pytest.skip("NEXUS_TEST_REDIS_URL not set")
    a = RedisRateLimiter(REDIS_URL, capacity=5, refill_per_s=0.01)
    b = RedisRateLimiter(REDIS_URL, capacity=5, refill_per_s=0.01)
    key = f"test-shared-{secrets.token_hex(4)}"
    decisions = [(a if i % 2 else b).hit(key) for i in range(5)]
    assert all(d.allowed for d in decisions)
    blocked = a.hit(key)
    assert not blocked.allowed
    assert blocked.retry_after_s > 0
    assert not b.hit(key).allowed


def test_workers_count_only_while_heartbeating(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, public_read=True)
    services = Services.create(settings)
    try:
        with TestClient(create_app(settings, services)) as client:
            body = _status(client)
            assert body["workers"] == []
            assert body["checks"]["workers"] is False  # type: ignore[index]
            assert body["status"] == "degraded"

            Worker(services, worker_id="w-status-test").run_once()  # empty queue: writes a heartbeat
            body = _status(client)
            assert [w["id"] for w in body["workers"]] == ["w-status-test"]  # type: ignore[union-attr]
            assert body["checks"]["workers"] is True  # type: ignore[index]
            assert body["status"] == "ok"

            # A worker that stopped heartbeating more than a minute ago is no longer counted.
            with services.db.session() as s:
                s.execute(update(WorkerHeartbeat).values(last_seen_at=now_ms() - 5 * 60_000))
            body = _status(client)
            assert body["workers"] == []
            assert body["status"] == "degraded"
    finally:
        services.close()


def test_database_down_is_reported(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, CLOSED_PORT_POSTGRES, public_read=True)
    services = Services.create(settings, migrate=False)
    try:
        with TestClient(create_app(settings, services)) as client:
            body = _status(client)
            assert body["status"] == "down"
            assert body["checks"]["database"] is False  # type: ignore[index]
            assert body["database"]["ok"] is False  # type: ignore[index]
            assert body["workers"] == []
            health = client.get("/api/v1/health").json()
            assert health["database"] is False
            assert health["status"] == "degraded"
    finally:
        services.close()
