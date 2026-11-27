"""System 01 — Market DNA endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from nexus.api.deps import ReadPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, ResultEnvelope
from nexus.core.timeutil import to_ms
from nexus.dna import service

router = APIRouter(prefix="/dna", tags=["market-dna"], responses=ERROR_RESPONSES)


def _range(start: str | None, end: str | None) -> tuple[int | None, int | None]:
    return (to_ms(start) if start else None, to_ms(end) if end else None)


def _out(result: Any) -> dict[str, Any]:
    out: dict[str, Any] = result.model_dump(mode="json")
    return out


@router.get("/{series_id}/volatility", response_model=ResultEnvelope, summary="Volatility estimators")
def volatility(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    window: int = Query(720, ge=10, le=20_000),
    ewma_lambda: float = Query(0.94, gt=0.5, lt=1.0),
) -> dict[str, Any]:
    return _out(service.volatility(s, series_id, *_range(start, end), window=window, ewma_lambda=ewma_lambda))


@router.get("/{series_id}/garch", response_model=ResultEnvelope, summary="GARCH(1,1) volatility clustering")
def garch(
    series_id: int, _: ReadPrincipal, s: SessionDep, start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    return _out(service.garch(s, series_id, *_range(start, end)))


@router.get("/{series_id}/regimes", response_model=ResultEnvelope, summary="Hidden Markov regimes")
def regimes(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    states: int = Query(2, ge=2, le=4),
    resolution: str | None = Query(None, pattern="^(1h|4h|1d)$"),
    seed: int = Query(0, ge=0),
) -> dict[str, Any]:
    return _out(
        service.regimes(s, series_id, *_range(start, end), n_states=states, resolution=resolution, seed=seed)
    )


@router.get("/{series_id}/anomalies", response_model=ResultEnvelope, summary="Statistical anomalies")
def anomalies(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    shock_threshold: float = Query(5.0, ge=2, le=50),
    volume_threshold: float = Query(6.0, ge=2, le=50),
    volume_window: int = Query(168, ge=20, le=5000),
) -> dict[str, Any]:
    return _out(
        service.anomalies(
            s,
            series_id,
            *_range(start, end),
            shock_threshold=shock_threshold,
            volume_threshold=volume_threshold,
            volume_window=volume_window,
        )
    )


@router.get("/{series_id}/seasonality", response_model=ResultEnvelope, summary="Time-of-day behaviour")
def seasonality(
    series_id: int, _: ReadPrincipal, s: SessionDep, start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    return _out(service.seasonal_profile(s, series_id, *_range(start, end)))


@router.get("/{series_id}/fingerprint", response_model=ResultEnvelope, summary="Behaviour fingerprint")
def fingerprint(
    series_id: int, _: ReadPrincipal, s: SessionDep, start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    return _out(service.behaviour_fingerprint(s, series_id, *_range(start, end)))


@router.get("/{series_id}/analogs", response_model=ResultEnvelope, summary="Historical analog windows")
def analogs(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    window: int = Query(30, ge=10, le=2000),
    k: int = Query(5, ge=1, le=20),
    horizon: int | None = Query(None, ge=1, le=2000),
    resolution: str | None = Query("1d", pattern="^(1h|4h|1d)$"),
) -> dict[str, Any]:
    return _out(
        service.analogs(s, series_id, window_bars=window, k=k, horizon_bars=horizon, resolution=resolution)
    )


class CorrelationIn(BaseModel):
    series_ids: list[int] = Field(min_length=2, max_length=60)
    start: str | None = None
    end: str | None = None
    method: str = Field(default="pearson", pattern="^(pearson|spearman)$")
    resolution: str | None = Field(default=None, pattern="^(1h|4h|1d)$")


@router.post("/correlation", response_model=ResultEnvelope, summary="Correlation matrix")
def correlation(body: CorrelationIn, _: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    return _out(
        service.correlation(
            s, body.series_ids, *_range(body.start, body.end), method=body.method, resolution=body.resolution
        )
    )


@router.get("/lead-lag", response_model=ResultEnvelope, summary="Lead–lag cross-correlation")
def lead_lag(
    a: int,
    b: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    max_lag: int = Query(12, ge=1, le=200),
    resolution: str | None = Query(None, pattern="^(1h|4h|1d)$"),
) -> dict[str, Any]:
    return _out(service.lead_lag_scan(s, a, b, *_range(start, end), max_lag=max_lag, resolution=resolution))


@router.get(
    "/rolling-correlation", response_model=ResultEnvelope, summary="Rolling correlation of two series"
)
def rolling_correlation(
    a: int,
    b: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    window: int = Query(720, ge=10, le=20_000),
    resolution: str | None = Query(None, pattern="^(1h|4h|1d)$"),
) -> dict[str, Any]:
    return _out(service.rolling_corr(s, a, b, *_range(start, end), window=window, resolution=resolution))
