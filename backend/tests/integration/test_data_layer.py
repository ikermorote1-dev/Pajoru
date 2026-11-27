from __future__ import annotations

import pytest

from nexus.core.errors import LookAheadError
from nexus.core.timeutil import to_ms
from nexus.data.ingest import ingest
from nexus.data.pit import PointInTimeView
from nexus.data.providers.synthetic import SyntheticProvider
from nexus.data.registry import find_series, load_bars, series_key, snapshot
from nexus.db.models import Bar, Event, IngestionRun
from nexus.services import Services

START, END = to_ms("2022-01-01"), to_ms("2022-03-31T23:00:00Z")


def test_ingest_is_idempotent(db_services: Services) -> None:
    """Acceptance B-3: re-ingesting the same range leaves rows and snapshot unchanged."""
    p = SyntheticProvider()
    first = ingest(db_services, p, "SYN-BTC", "1h", START, END)
    second = ingest(db_services, p, "SYN-BTC", "1h", START, END)
    assert first["rows_written"] == second["rows_written"] == 90 * 24
    assert first["snapshot"]["sha256"] == second["snapshot"]["sha256"]
    with db_services.db.session() as s:
        series = find_series(s, series_key("synthetic", "SYN-BTC", "1h"))
        assert series is not None
        assert series.row_count == 90 * 24
        assert series.synthetic is True  # acceptance B-5 (storage side)
        assert series.quality["score"] > 90
        assert s.query(IngestionRun).count() == 2


def test_snapshot_changes_when_data_changes(db_services: Services) -> None:
    p = SyntheticProvider()
    ingest(db_services, p, "SYN-ETH", "1h", START, END)
    with db_services.db.session() as s:
        series = find_series(s, series_key("synthetic", "SYN-ETH", "1h"))
        assert series is not None
        before = snapshot(s, series).sha256
        bar = s.get(Bar, (series.id, START))
        assert bar is not None
        bar.close = bar.close * 1.000001
        s.flush()
        assert snapshot(s, series).sha256 != before


def test_funding_ingest(db_services: Services) -> None:
    res = ingest(db_services, SyntheticProvider(), "SYN-BTC", "1h", START, END, kind="funding")
    assert res["rows_written"] == 90 * 3


def test_point_in_time_view_blocks_look_ahead(db_services: Services) -> None:
    ingest(db_services, SyntheticProvider(), "SYN-SOL", "1h", START, END)
    cursor = to_ms("2022-02-01")
    with db_services.db.session() as s:
        series = find_series(s, series_key("synthetic", "SYN-SOL", "1h"))
        assert series is not None
        view = PointInTimeView(s, cursor)
        bars = view.bars(series.id, START)
        assert int(bars.ts.max()) <= cursor
        assert len(view.recent_bars(series.id, 24)) == 24
        assert int(view.recent_bars(series.id, 24).ts.max()) == cursor
        with pytest.raises(LookAheadError):
            view.bars(series.id, START, cursor + 1)
        assert len(load_bars(s, series.id)) > len(bars)


def test_point_in_time_events(db_services: Services) -> None:
    t = to_ms("2022-02-01")
    with db_services.db.session() as s:
        s.add_all(
            [
                Event(title="past unscheduled", category="test", occurs_at=t - 10, known_at=t - 10),
                Event(title="future unscheduled", category="test", occurs_at=t + 10, known_at=t + 10),
                Event(
                    title="future scheduled, announced",
                    category="test",
                    occurs_at=t + 10,
                    known_at=t - 100,
                    scheduled=True,
                ),
                Event(
                    title="future scheduled, not yet announced",
                    category="test",
                    occurs_at=t + 20,
                    known_at=t + 5,
                    scheduled=True,
                ),
            ]
        )
        s.flush()
        titles = {e.title for e in PointInTimeView(s, t).events()}
        assert titles == {"past unscheduled", "future scheduled, announced"}
        titles_strict = {e.title for e in PointInTimeView(s, t).events(include_upcoming_scheduled=False)}
        assert titles_strict == {"past unscheduled"}
