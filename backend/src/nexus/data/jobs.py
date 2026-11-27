"""Background job handlers for the data layer."""

from __future__ import annotations

from typing import Any

from nexus.core.timeutil import to_ms
from nexus.data.ingest import build_provider, ingest
from nexus.jobs.queue import JobContext, job_handler


@job_handler("data.ingest")
def ingest_job(ctx: JobContext) -> dict[str, Any]:
    p = ctx.params
    provider = build_provider(p["provider"], ctx.services)
    ctx.progress(0.05, f"fetching {p['symbol']} {p.get('resolution', '')} from {provider.name}", force=True)
    result = ingest(
        ctx.services,
        provider,
        p["symbol"],
        p.get("resolution", "1h"),
        to_ms(p["start"]),
        to_ms(p["end"]),
        kind=p.get("kind", "ohlcv"),
    )
    ctx.progress(1.0, "stored", force=True)
    return result
