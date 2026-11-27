"""Ingestion service: provider → validation → storage, with a recorded IngestionRun."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from nexus.core.errors import NexusError, ValidationFailed
from nexus.core.timeutil import now_ms, resolution_ms
from nexus.data.providers.base import HttpClient, Provider
from nexus.data.providers.binance_archive import BinanceArchiveProvider
from nexus.data.providers.hyperliquid import HyperliquidProvider
from nexus.data.providers.synthetic import SyntheticProvider
from nexus.data.quality import assess_quality
from nexus.data.registry import (
    get_or_create_series,
    refresh_series_stats,
    snapshot,
    upsert_bars,
    upsert_funding,
)
from nexus.db.models import IngestionRun

if TYPE_CHECKING:
    from nexus.services import Services

log = logging.getLogger(__name__)

PROVIDERS = ("synthetic", "binance_um", "hyperliquid")


def build_provider(name: str, services: Services) -> Provider:
    settings = services.settings
    http = HttpClient(timeout_s=settings.provider_timeout_s)
    if name == "synthetic":
        return SyntheticProvider()
    if name == "binance_um":
        return BinanceArchiveProvider(settings.binance_archive_base_url, store=services.store, http=http)
    if name == "hyperliquid":
        return HyperliquidProvider(settings.hyperliquid_api_url, http=http)
    raise ValidationFailed(f"unknown provider {name!r}", details={"providers": list(PROVIDERS)})


def ingest(
    services: Services,
    provider: Provider,
    symbol: str,
    resolution: str,
    start_ms: int,
    end_ms: int,
    *,
    kind: str = "ohlcv",
) -> dict[str, Any]:
    """Fetch, validate and store one series range. Idempotent for unchanged upstream data."""
    if end_ms < start_ms:
        raise ValidationFailed("end must be after start")
    if kind == "ohlcv":
        provider.check_resolution(resolution)
        resolution_ms(resolution)
    elif kind == "funding":
        if not provider.supports_funding:
            raise ValidationFailed(f"provider {provider.name} has no funding data")
        resolution = "funding"
    else:
        raise ValidationFailed(f"unknown series kind {kind!r}")

    info = provider.symbol_info(symbol)
    with services.db.session() as s:
        series = get_or_create_series(s, provider, info, resolution, kind)
        run = IngestionRun(
            series_id=series.id,
            provider=provider.name,
            symbol=info.symbol,
            resolution=resolution,
            kind=kind,
            requested_start=start_ms,
            requested_end=end_ms,
        )
        s.add(run)
        s.flush()
        run_id, series_id = run.id, series.id

    try:
        if kind == "ohlcv":
            fetched = provider.fetch_bars(info.symbol, resolution, start_ms, end_ms)
            quality = (
                assess_quality(fetched.bars, resolution_ms(resolution)).to_dict() if len(fetched.bars) else {}
            )
            received = len(fetched.bars)
            sources, warnings = fetched.sources, fetched.warnings
        else:
            fres = provider.fetch_funding(info.symbol, start_ms, end_ms)
            quality, received = {}, len(fres.funding)
            sources, warnings = fres.sources, fres.warnings
        with services.db.session() as s:
            series = s.get_one(type(series), series_id)
            written = (
                upsert_bars(s, series, fetched.bars)
                if kind == "ohlcv"
                else upsert_funding(s, series, fres.funding)
            )
            refresh_series_stats(s, series)
            snap = snapshot(s, series, start_ms, end_ms).to_dict() if kind == "ohlcv" else None
            run = s.get_one(IngestionRun, run_id)
            run.status = "succeeded"
            run.finished_at = now_ms()
            run.rows_received = received
            run.rows_written = written
            run.sources = [src.to_dict() for src in sources]
            run.warnings = list(warnings)
            run.quality = quality
        log.info(
            "ingestion succeeded", extra={"series_id": series_id, "rows": written, "provider": provider.name}
        )
        return {
            "run_id": run_id,
            "series_id": series_id,
            "rows_received": received,
            "rows_written": written,
            "sources": len(sources),
            "checksums_verified": sum(1 for src in sources if src.checksum_verified),
            "warnings": warnings,
            "snapshot": snap,
        }
    except Exception as exc:
        with services.db.session() as s:
            run = s.get_one(IngestionRun, run_id)
            run.status = "failed"
            run.finished_at = now_ms()
            run.error = f"{type(exc).__name__}: {exc}"
        if not isinstance(exc, NexusError):
            log.exception("ingestion failed")
        raise
