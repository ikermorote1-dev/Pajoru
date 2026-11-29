from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from nexus.config import Settings
from nexus.services import Services

FIXTURES = Path(__file__).parent / "fixtures"
POSTGRES_URL = os.environ.get("NEXUS_TEST_POSTGRES_URL")  # e.g. postgresql://postgres@127.0.0.1:55432/postgres
REDIS_URL = os.environ.get("NEXUS_TEST_REDIS_URL")


def make_settings(tmp_path: Path, database_url: str | None = None, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "env": "test",
        "database_url": database_url or f"sqlite:///{tmp_path}/nexus-test.db",
        "object_store_path": tmp_path / "objects",
        "embedded_worker": False,
        "log_json": False,
        "rate_limit_capacity": 1000,
        "rate_limit_refill_per_s": 1000.0,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def services(settings: Settings) -> Iterator[Services]:
    svc = Services.create(settings)
    yield svc
    svc.close()


@pytest.fixture
def postgres_url() -> Iterator[str]:
    """A fresh, empty PostgreSQL database for one test."""
    if not POSTGRES_URL:
        pytest.skip("NEXUS_TEST_POSTGRES_URL not set")
    name = f"nexus_t_{secrets.token_hex(4)}"
    admin = create_engine(POSTGRES_URL.replace("postgresql://", "postgresql+psycopg://"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    base = POSTGRES_URL.rsplit("/", 1)[0]
    yield f"{base}/{name}"
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def db_services(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Services]:
    """Services on SQLite and, when configured, on PostgreSQL."""
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_url")
        svc = Services.create(make_settings(tmp_path, url))
    else:
        svc = Services.create(make_settings(tmp_path))
    yield svc
    svc.close()


@pytest.fixture(autouse=True)
def _fresh_mfp_budgets() -> Iterator[None]:
    """Each test starts with an empty per-key GET budget and no cached account reads."""
    from nexus.risk import mfp_api, mfp_connections, mfp_history

    mfp_api.reset_budgets()
    mfp_history.reset_account_cache()
    mfp_connections.reset()
    yield
    mfp_api.reset_budgets()
    mfp_history.reset_account_cache()
    mfp_connections.reset()
