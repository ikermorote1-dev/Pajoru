"""Series registry, bars, quality reports and ingestion jobs."""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import JobRef
from nexus.core.errors import NotFound, ValidationFailed
from nexus.core.timeutil import RESOLUTIONS, iso, to_ms
from nexus.data.ingest import PROVIDERS, build_provider
from nexus.data.providers.csv_import import parse_ohlcv_csv
from nexus.data.providers.synthetic import UNIVERSE, ground_truth
from nexus.data.registry import (
    get_series,
    list_series,
    load_bars,
    load_funding,
    refresh_series_stats,
    upsert_bars,
)
from nexus.db.models import IngestionRun, Series

router = APIRouter(tags=["data"])


def series_out(row: Series) -> dict[str, Any]:
    return {
        "id": row.id,
        "key": row.key,
        "provider": row.provider,
        "provider_name": (row.meta or {}).get("provider_display_name", row.provider),
        "symbol": row.symbol,
        "kind": row.kind,
        "resolution": row.resolution,
        "asset_class": row.asset_class,
        "base_asset": row.base_asset,
        "quote_asset": row.quote_asset,
        "timezone": "UTC",
        "source_timezone": row.source_timezone,
        "license": row.license,
        "update_frequency": row.update_frequency,
        "synthetic": row.synthetic,
        "description": row.description,
        "first_ts": row.first_ts,
        "last_ts": row.last_ts,
        "first": iso(row.first_ts) if row.first_ts else None,
        "last": iso(row.last_ts) if row.last_ts else None,
        "rows": row.row_count,
        "expected_rows": row.expected_count,
        "missing_rows": max(0, row.expected_count - row.row_count) if row.kind == "ohlcv" else None,
        "quality_score": (row.quality or {}).get("score"),
    }


@router.get("/series", summary="List registered series with provenance metadata")
def get_series_list(
    _: ReadPrincipal, s: SessionDep, kind: str | None = None, synthetic: bool | None = None
) -> dict[str, Any]:
    return {"items": [series_out(r) for r in list_series(s, kind=kind, synthetic=synthetic)]}


@router.get("/series/{series_id}", summary="Series metadata and full quality report")
def get_one_series(series_id: int, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    row = get_series(s, series_id)
    runs = s.scalars(
        select(IngestionRun)
        .where(IngestionRun.series_id == series_id)
        .order_by(IngestionRun.started_at.desc())
        .limit(10)
    )
    return {
        **series_out(row),
        "quality": row.quality,
        "ingestion_runs": [
            {
                "id": r.id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "rows_written": r.rows_written,
                "sources": len(r.sources or []),
                "checksums_verified": sum(1 for x in (r.sources or []) if x.get("checksum_verified")),
                "warnings": r.warnings,
                "error": r.error,
            }
            for r in runs
        ],
    }


@router.get("/series/{series_id}/bars", summary="OHLCV bars (observed data)")
def get_bars(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    services: ServicesDep,
    start: str | None = None,
    end: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=200_000, description="most recent N bars"),
    max_points: int | None = Query(
        default=None,
        ge=10,
        le=20_000,
        description="Aggregate into coarser UTC buckets (open first, high max, low min, close last, volume sum) "
        "so that at most this many bars are returned; the response states the resolution used.",
    ),
) -> dict[str, Any]:
    row = get_series(s, series_id)
    bars = load_bars(s, series_id, to_ms(start) if start else None, to_ms(end) if end else None, limit=limit)
    if len(bars) > services.settings.max_bars_per_request:
        raise ValidationFailed("too many bars requested; narrow the range or use max_points")
    native = RESOLUTIONS.get(row.resolution) or (int(np.min(np.diff(bars.ts))) if len(bars) > 1 else 3_600_000)
    step = native
    if max_points and len(bars) > max_points:
        bars, step = bars.aggregate_to(max_points, native)
    return {
        "status": "observed",
        "series": series_out(row),
        "downsampled": step != native,
        "resolution": _step_label(step),
        "aggregation": "ohlcv_resample" if step != native else None,
        "columns": ["ts", "open", "high", "low", "close", "volume"],
        "rows": [
            [
                int(bars.ts[i]),
                float(bars.open[i]),
                float(bars.high[i]),
                float(bars.low[i]),
                float(bars.close[i]),
                float(bars.volume[i]),
            ]
            for i in range(len(bars))
        ],
    }


def _step_label(step_ms: int) -> str:
    for unit, ms in (("d", 86_400_000), ("h", 3_600_000), ("m", 60_000)):
        if step_ms % ms == 0:
            return f"{step_ms // ms}{unit}"
    return f"{step_ms}ms"


@router.get("/series/{series_id}/funding", summary="Funding rates (observed data)")
def get_funding(
    series_id: int, _: ReadPrincipal, s: SessionDep, start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    row = get_series(s, series_id)
    if row.kind != "funding":
        raise ValidationFailed("not a funding series")
    f = load_funding(s, series_id, to_ms(start) if start else None, to_ms(end) if end else None)
    return {
        "status": "observed",
        "series": series_out(row),
        "rows": [[int(f.ts[i]), float(f.rate[i]), float(f.interval_hours[i])] for i in range(len(f))],
    }


@router.get("/data/providers", summary="Available data providers")
def providers(_: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    out = []
    for name in PROVIDERS:
        p = build_provider(name, services)
        out.append(
            {
                "name": p.name,
                "display_name": p.display_name,
                "license": p.license,
                "update_frequency": p.update_frequency,
                "synthetic": p.synthetic,
                "resolutions": list(p.supported_resolutions),
                "funding": p.supports_funding,
            }
        )
    return {"items": out, "synthetic_universe": [a.symbol for a in UNIVERSE]}


class IngestIn(BaseModel):
    provider: str = Field(examples=["binance_um"])
    symbol: str = Field(max_length=60, examples=["BTCUSDT"])
    resolution: str = Field(default="1h")
    start: str = Field(examples=["2024-01-01"])
    end: str = Field(examples=["2024-06-30T23:00:00Z"])
    kind: str = Field(default="ohlcv", pattern="^(ohlcv|funding)$")


@router.post("/data/ingest", response_model=JobRef, status_code=202, summary="Queue an ingestion job")
def queue_ingest(body: IngestIn, principal: ResearchPrincipal, services: ServicesDep) -> JobRef:
    if body.provider not in PROVIDERS:
        raise ValidationFailed(f"unknown provider {body.provider}", details={"providers": list(PROVIDERS)})
    if to_ms(body.end) < to_ms(body.start):
        raise ValidationFailed("end must be after start")
    job = services.queue.enqueue("data.ingest", body.model_dump(), owner_id=principal.user_id)
    return JobRef(job_id=job.id, status=job.status, poll=f"/api/v1/jobs/{job.id}")


@router.post("/data/upload", summary="Import an OHLCV CSV file as a user series")
async def upload_csv(
    principal: ResearchPrincipal,
    s: SessionDep,
    file: UploadFile = File(...),
    symbol: str = Form(..., max_length=60),
    resolution: str = Form("1h"),
    source_timezone: str | None = Form(None),
) -> dict[str, Any]:
    from nexus.data.providers.base import Provider, SymbolInfo
    from nexus.data.registry import get_or_create_series

    raw = await file.read(25 * 1024 * 1024 + 1)
    if len(raw) > 25 * 1024 * 1024:
        raise ValidationFailed("file too large (max 25 MB)")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationFailed("file must be UTF-8 CSV") from exc
    bars = parse_ohlcv_csv(text, source_timezone=source_timezone)

    class _Upload(Provider):
        name = "upload"
        display_name = "User upload (CSV)"
        license = "Provided by the uploading user; terms unknown to Pajoru"
        update_frequency = "manual"
        supported_resolutions = (resolution,)

        def symbol_info(self, symbol: str) -> SymbolInfo:
            return SymbolInfo(symbol, None, None, "user_upload", f"{symbol} uploaded by {principal.email}")

        def fetch_bars(self, symbol: str, resolution: str, start_ms: int, end_ms: int) -> Any:
            raise NotImplementedError

    provider = _Upload()
    sym = f"{symbol}@{(principal.user_id or 'anon')[-6:]}"
    series = get_or_create_series(s, provider, provider.symbol_info(sym), resolution)
    series.source_timezone = source_timezone or "UTC"
    written = upsert_bars(s, series, bars)
    refresh_series_stats(s, series)
    return {"series": series_out(series), "rows_written": written, "quality": series.quality}


@router.get("/data/synthetic/ground-truth/{symbol}", summary="Ground truth of the synthetic generator")
def synthetic_truth(symbol: str, _: ReadPrincipal) -> dict[str, Any]:
    if symbol not in {a.symbol for a in UNIVERSE}:
        raise NotFound("unknown synthetic symbol")
    return {"status": "simulated", "value": ground_truth(symbol)}
