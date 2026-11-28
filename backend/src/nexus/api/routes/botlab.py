"""Bot Lab endpoints (System 08): backtests of rule-based bots with prop-firm costs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from nexus.api.deps import ReadPrincipal, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, ResultEnvelope
from nexus.botlab import engine, service
from nexus.risk import service as risk_service

router = APIRouter(prefix="/botlab", tags=["quant-laboratory"], responses=ERROR_RESPONSES)


class ExitsIn(BaseModel):
    stop_atr: float = Field(default=1.5, gt=0, le=20)
    target_r: float = Field(default=2.0, gt=0, le=20)
    atr_period: int = Field(default=14, ge=2, le=200)
    max_hold_bars: int | None = Field(default=None, ge=1, le=10_000)


class CostsIn(BaseModel):
    commission_per_fill: float = Field(default=0.0003, ge=0, lt=0.01)
    entry_slippage_bps: float = Field(default=1.0, ge=0, le=100)
    stop_slippage_bps: float = Field(default=2.0, ge=0, le=200)
    swap_per_day: float = Field(default=0.0003, ge=0, lt=0.01)


class RiskIn(BaseModel):
    profile_id: str | None = Field(default="mfp-signature", description="rule profile for the evaluation runs")
    params: dict[str, Any] | None = Field(default=None, description="explicit rules (e.g. a live account's)")
    account_size: float | None = Field(default=None, gt=0)
    risk_pct: float = Field(default=0.25, gt=0, le=5)
    max_positions: int = Field(default=8, ge=1, le=30)
    reserve_frac: float = Field(default=0.4, ge=0, lt=1, description="share of the daily limit never spent")


class BacktestIn(BaseModel):
    series_ids: list[int] = Field(min_length=1, max_length=12)
    timeframe: str | None = Field(default="4h", description="resample the stored bars (e.g. 1h, 4h, 1d)")
    strategy: str = Field(default="ema_cross")
    grid: dict[str, list[float]] | None = Field(default=None, description="parameter values to try (≤ 36 combinations)")
    exits: ExitsIn = Field(default_factory=ExitsIn)
    costs: CostsIn = Field(default_factory=CostsIn)
    train_frac: float = Field(default=0.6, ge=0.2, le=0.9)
    risk: RiskIn = Field(default_factory=RiskIn)
    seed: int = Field(default=0, ge=0)


@router.get("/strategies", summary="Available bot strategies, their parameters and the cost presets")
def strategies(_: ReadPrincipal) -> dict[str, Any]:
    return {
        "items": [{"id": k, **v} for k, v in engine.STRATEGIES.items()],
        "cost_presets": {"myfundedperps_crypto": engine.MFP_CRYPTO_COSTS},
    }


@router.post(
    "/backtest", response_model=ResultEnvelope, summary="Backtest a bot: train/test verdict and evaluation runs"
)
def backtest(body: BacktestIn, principal: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    rules = None
    if body.risk.profile_id or body.risk.params:
        params, _ = risk_service.resolve_params(
            s,
            None if body.risk.params else body.risk.profile_id,
            body.risk.params,
            principal.user_id,
            body.risk.account_size,
        )
        rules = params.model_dump()
    res = service.backtest(
        s,
        body.series_ids,
        timeframe=body.timeframe,
        strategy=body.strategy,
        grid=body.grid,
        exits=engine.Exits(**body.exits.model_dump()),
        costs=engine.Costs(**body.costs.model_dump()),
        train_frac=body.train_frac,
        rules=rules,
        risk_pct=body.risk.risk_pct,
        max_positions=body.risk.max_positions,
        reserve_frac=body.risk.reserve_frac,
        seed=body.seed,
    )
    out: dict[str, Any] = res.model_dump(mode="json")
    return out
