"""Series registry: persistence of series metadata, bars and funding rates."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from nexus.core.bars import Bars
from nexus.core.errors import NotFound, ValidationFailed
from nexus.core.hashing import snapshot_hash
from nexus.core.timeutil import resolution_ms
from nexus.data.providers.base import Funding, Provider, SymbolInfo
from nexus.data.quality import assess_quality
from nexus.db.models import Bar, FundingRate, Series

log = logging.getLogger(__name__)

CHUNK = 5000


def series_key(provider: str, symbol: str, resolution: str, kind: str = "ohlcv") -> str:
    return f"{provider}:{symbol}:{resolution}:{kind}"


@dataclass(frozen=True)
class Snapshot:
    series_id: int
    series_key: str
    start_ms: int
    end_ms: int
    rows: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "series_id": self.series_id,
            "series_key": self.series_key,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "rows": self.rows,
            "sha256": self.sha256,
        }


def get_or_create_series(
    s: Session, provider: Provider, info: SymbolInfo, resolution: str, kind: str = "ohlcv"
) -> Series:
    key = series_key(provider.name, info.symbol, resolution, kind)
    row = s.scalar(select(Series).where(Series.key == key))
    if row is not None:
        return row
    row = Series(
        key=key,
        provider=provider.name,
        symbol=info.symbol,
        kind=kind,
        resolution=resolution,
        asset_class=info.asset_class,
        base_asset=info.base_asset,
        quote_asset=info.quote_asset,
        source_timezone="UTC",
        license=provider.license,
        update_frequency=provider.update_frequency,
        synthetic=provider.synthetic,
        description=info.description,
        meta={"provider_display_name": provider.display_name},
    )
    s.add(row)
    s.flush()
    return row


def get_series(s: Session, series_id: int) -> Series:
    row = s.get(Series, series_id)
    if row is None:
        raise NotFound(f"series {series_id} not found")
    return row


def find_series(s: Session, key: str) -> Series | None:
    return s.scalar(select(Series).where(Series.key == key))


def list_series(s: Session, *, kind: str | None = None, synthetic: bool | None = None) -> list[Series]:
    stmt = select(Series).order_by(Series.provider, Series.symbol, Series.resolution)
    if kind is not None:
        stmt = stmt.where(Series.kind == kind)
    if synthetic is not None:
        stmt = stmt.where(Series.synthetic == synthetic)
    return list(s.scalars(stmt))


def _upsert(s: Session, table: Any, rows: list[dict[str, Any]], update_cols: Iterable[str]) -> None:
    if not rows:
        return
    dialect = s.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    # Stay below the bound-parameter limits (SQLite 32 766, PostgreSQL 65 535).
    max_params = 60_000 if dialect == "postgresql" else 30_000
    step = max(1, min(CHUNK, max_params // max(len(rows[0]), 1)))
    for i in range(0, len(rows), step):
        chunk = rows[i : i + step]
        stmt = insert(table).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=["series_id", "ts"],
            set_={c: getattr(stmt.excluded, c) for c in update_cols},
        )
        s.execute(stmt)


def upsert_bars(s: Session, series: Series, bars: Bars) -> int:
    if series.kind != "ohlcv":
        raise ValidationFailed("bars can only be written to an ohlcv series")
    qv = bars.quote_volume
    tr = bars.trades
    rows = [
        {
            "series_id": series.id,
            "ts": int(bars.ts[i]),
            "open": float(bars.open[i]),
            "high": float(bars.high[i]),
            "low": float(bars.low[i]),
            "close": float(bars.close[i]),
            "volume": float(bars.volume[i]),
            "quote_volume": None if qv is None or not np.isfinite(qv[i]) else float(qv[i]),
            "trades": None if tr is None or not np.isfinite(tr[i]) else float(tr[i]),
        }
        for i in range(len(bars))
    ]
    _upsert(s, Bar.__table__, rows, ("open", "high", "low", "close", "volume", "quote_volume", "trades"))
    return len(rows)


def upsert_funding(s: Session, series: Series, funding: Funding) -> int:
    if series.kind != "funding":
        raise ValidationFailed("funding rates can only be written to a funding series")
    prem = funding.premium
    rows = [
        {
            "series_id": series.id,
            "ts": int(funding.ts[i]),
            "rate": float(funding.rate[i]),
            "interval_hours": float(funding.interval_hours[i]),
            "premium": None if prem is None or not np.isfinite(prem[i]) else float(prem[i]),
        }
        for i in range(len(funding))
    ]
    _upsert(s, FundingRate.__table__, rows, ("rate", "interval_hours", "premium"))
    return len(rows)


def load_bars(
    s: Session,
    series_id: int,
    start_ms: int | None = None,
    end_ms: int | None = None,
    *,
    limit: int | None = None,
) -> Bars:
    stmt = select(
        Bar.ts, Bar.open, Bar.high, Bar.low, Bar.close, Bar.volume, Bar.quote_volume, Bar.trades
    ).where(Bar.series_id == series_id)
    if start_ms is not None:
        stmt = stmt.where(Bar.ts >= start_ms)
    if end_ms is not None:
        stmt = stmt.where(Bar.ts <= end_ms)
    if limit is not None:
        # most recent `limit` bars, returned in ascending order
        stmt = stmt.order_by(Bar.ts.desc()).limit(limit)
    else:
        stmt = stmt.order_by(Bar.ts.asc())
    rows = s.execute(stmt).all()
    if limit is not None:
        rows = rows[::-1]
    if not rows:
        return Bars.empty()
    arr = np.array([tuple(np.nan if v is None else v for v in r) for r in rows], dtype=np.float64)
    return Bars(
        ts=arr[:, 0].astype(np.int64),
        open=arr[:, 1],
        high=arr[:, 2],
        low=arr[:, 3],
        close=arr[:, 4],
        volume=arr[:, 5],
        quote_volume=arr[:, 6],
        trades=arr[:, 7],
    )


def load_funding(
    s: Session, series_id: int, start_ms: int | None = None, end_ms: int | None = None
) -> Funding:
    stmt = select(FundingRate.ts, FundingRate.rate, FundingRate.interval_hours, FundingRate.premium).where(
        FundingRate.series_id == series_id
    )
    if start_ms is not None:
        stmt = stmt.where(FundingRate.ts >= start_ms)
    if end_ms is not None:
        stmt = stmt.where(FundingRate.ts <= end_ms)
    rows = s.execute(stmt.order_by(FundingRate.ts)).all()
    if not rows:
        return Funding.empty()
    arr = np.array([tuple(np.nan if v is None else v for v in r) for r in rows], dtype=np.float64)
    return Funding(ts=arr[:, 0].astype(np.int64), rate=arr[:, 1], interval_hours=arr[:, 2], premium=arr[:, 3])


def refresh_series_stats(s: Session, series: Series) -> None:
    """Recompute first/last/count and the quality report from stored data."""
    if series.kind == "ohlcv":
        bars = load_bars(s, series.id)
        series.row_count = len(bars)
        series.first_ts = int(bars.ts[0]) if len(bars) else None
        series.last_ts = int(bars.ts[-1]) if len(bars) else None
        report = assess_quality(bars, resolution_ms(series.resolution))
        series.expected_count = report.expected_rows
        series.quality = report.to_dict()
    else:
        count, first, last = s.execute(
            select(func.count(), func.min(FundingRate.ts), func.max(FundingRate.ts)).where(
                FundingRate.series_id == series.id
            )
        ).one()
        series.row_count = int(count)
        series.first_ts = first
        series.last_ts = last
        series.quality = {"rows": int(count)}


def snapshot(s: Session, series: Series, start_ms: int | None = None, end_ms: int | None = None) -> Snapshot:
    bars = load_bars(s, series.id, start_ms, end_ms)
    return snapshot_of(series, bars)


def snapshot_of(series: Series, bars: Bars) -> Snapshot:
    digest = snapshot_hash(series.key, bars.ts, bars.columns())
    return Snapshot(
        series_id=series.id,
        series_key=series.key,
        start_ms=int(bars.ts[0]) if len(bars) else 0,
        end_ms=int(bars.ts[-1]) if len(bars) else 0,
        rows=len(bars),
        sha256=digest,
    )


def delete_series(s: Session, series_id: int) -> None:
    s.execute(delete(Bar).where(Bar.series_id == series_id))
    s.execute(delete(FundingRate).where(FundingRate.series_id == series_id))
    s.execute(delete(Series).where(Series.id == series_id))
