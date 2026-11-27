"""Database migration tests: upgrade → downgrade → upgrade, and model/migration parity."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from nexus.db.engine import normalise_url
from nexus.db.migrate import downgrade, upgrade
from nexus.db.models import Base


def _roundtrip(url: str) -> None:
    upgrade(url)
    engine = create_engine(normalise_url(url))
    tables = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"models and migrations disagree: {diff}"
    engine.dispose()
    downgrade(url, "base")
    engine = create_engine(normalise_url(url))
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()
    upgrade(url)


def test_sqlite_roundtrip(tmp_path: Path) -> None:
    _roundtrip(f"sqlite:///{tmp_path}/m.db")


@pytest.mark.postgres
def test_postgres_roundtrip(postgres_url: str) -> None:
    _roundtrip(postgres_url)


@pytest.mark.postgres
def test_concurrent_upgrades_on_an_empty_database(postgres_url: str) -> None:
    """API and worker containers start together and both migrate; neither may fail.

    Separate processes, as in deployment (Alembic's environment context is process-global).
    """
    import subprocess
    import sys

    code = "import sys; from nexus.db.migrate import upgrade; upgrade(sys.argv[1])"
    procs = [
        subprocess.Popen([sys.executable, "-c", code, postgres_url], stderr=subprocess.PIPE, text=True)
        for _ in range(3)
    ]
    results = [(p.wait(timeout=120), p.stderr.read() if p.stderr else "") for p in procs]
    assert all(rc == 0 for rc, _ in results), [err[-600:] for rc, err in results if rc != 0]
    engine = create_engine(normalise_url(postgres_url))
    try:
        assert "series" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
