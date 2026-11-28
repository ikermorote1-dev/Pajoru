"""System 06 — Risk Intelligence endpoints (incl. MyFundedPerps rule profiles and simulator)."""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import BaseModel, Field, SecretStr

from nexus.api.deps import ReadPrincipal, ResearchPrincipal, ServicesDep, SessionDep
from nexus.api.schemas import ERROR_RESPONSES, JobRef, ResultEnvelope
from nexus.butterfly.prop_challenge import TradeModel
from nexus.core.errors import ValidationFailed
from nexus.core.timeutil import now_ms, to_ms
from nexus.db.models import TradingAccount
from nexus.risk import mfp_api, mfp_history, service
from nexus.risk.accounts import parse_statement_csv
from nexus.risk.rules import RuleParams

router = APIRouter(prefix="/risk", tags=["risk-intelligence"], responses=ERROR_RESPONSES)


def _out(res: Any) -> dict[str, Any]:
    out: dict[str, Any] = res.model_dump(mode="json")
    return out


@router.get("/profiles", summary="Built-in and personal rule profiles")
def list_profiles(principal: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    service.ensure_builtin_profiles(s)
    return {"items": service.profiles(s, principal.user_id)}


class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    firm: str | None = Field(default=None, max_length=120)
    params: RuleParams
    source_note: str | None = Field(default=None, max_length=1000)


@router.post("/profiles", summary="Create a personal rule profile")
def create_profile(body: ProfileIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    row = service.create_profile(
        s, body.name, body.params, principal.user_id, body.firm, {"notes": body.source_note or "user-defined"}
    )
    return service.profile_out(row)


class EquityIn(BaseModel):
    equity: list[tuple[int | str, float]] = Field(
        min_length=2, max_length=500_000, description="[[timestamp, equity], ...]"
    )
    profile_id: str | None = None
    params: dict[str, Any] | None = None
    account_size: float | None = Field(default=None, gt=0)


@router.post("/analyze-equity", response_model=ResultEnvelope, summary="Stateless rule compliance + risk report")
def analyze_equity(body: EquityIn, principal: ReadPrincipal, s: SessionDep) -> dict[str, Any]:
    params, profile = service.resolve_params(s, body.profile_id, body.params, principal.user_id, body.account_size)
    ts = np.array([to_ms(t) if isinstance(t, str) else int(t) for t, _ in body.equity], dtype=np.int64)
    eq = np.array([v for _, v in body.equity], dtype=np.float64)
    if np.any(eq <= 0):
        raise ValidationFailed("equity values must be positive")
    return _out(service.equity_report(ts, eq, params, profile=profile))


class ModelIn(BaseModel):
    kind: str = Field(default="parametric", pattern="^(parametric|empirical)$")
    win_rate: float = Field(default=0.5, gt=0, lt=1)
    reward_risk: float = Field(default=1.5, gt=0, le=50)
    r_multiples: list[float] = Field(default_factory=list, max_length=100_000)
    trades_per_day: float = Field(default=3.0, gt=0, le=100)
    poisson_trades: bool = True
    stop_distance_pct: float = Field(default=0.01, gt=0, lt=1)
    hold_hours: float = Field(default=0.0, ge=0, le=8760, description="average holding time (swap cost)")


class ChallengeIn(BaseModel):
    profile_id: str | None = "mfp-signature"
    params: dict[str, Any] | None = None
    account_size: float | None = Field(default=None, gt=0)
    model: ModelIn = Field(default_factory=ModelIn)
    risk_grid: list[float] = Field(
        default_factory=lambda: [0.0025, 0.005, 0.0075, 0.01, 0.015, 0.02], min_length=1, max_length=40
    )
    n_paths: int = Field(default=4000, ge=100, le=50_000)
    max_days: int = Field(default=90, ge=1, le=730)
    seed: int = Field(default=0, ge=0)
    account_id: str | None = Field(default=None, description="use this account's fills as empirical R-multiples")
    risk_amount_for_r: float | None = Field(default=None, gt=0)


@router.post("/prop-challenge", response_model=ResultEnvelope, summary="Prop Challenge Simulator (simulated)")
def prop_challenge(body: ChallengeIn, principal: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    if body.n_paths * len(body.risk_grid) > services.settings.max_mc_paths * 10:
        raise ValidationFailed("n_paths × risk levels exceeds the per-request limit")
    params, profile = service.resolve_params(s, body.profile_id, body.params, principal.user_id, body.account_size)
    m = body.model
    r_mult = tuple(m.r_multiples)
    if body.account_id:
        from nexus.risk.accounts import r_multiples

        acc = service.get_account(s, body.account_id, principal.user_id)
        risk_amt = body.risk_amount_for_r or acc.starting_balance * 0.01
        r_mult = tuple(r_multiples(service.account_fills(s, acc), risk_amt))
    model = TradeModel(
        kind="empirical" if body.account_id else m.kind,
        win_rate=m.win_rate,
        reward_risk=m.reward_risk,
        r_multiples=r_mult,
        trades_per_day=m.trades_per_day,
        poisson_trades=m.poisson_trades,
        stop_distance_pct=m.stop_distance_pct,
        hold_hours=m.hold_hours,
    )
    return _out(
        service.prop_challenge(
            params,
            model,
            body.risk_grid,
            n_paths=body.n_paths,
            max_days=body.max_days,
            seed=body.seed,
            profile=profile,
        )
    )


@router.get("/series/{series_id}/tail", response_model=ResultEnvelope, summary="VaR / ES of an asset")
def series_tail(
    series_id: int,
    _: ReadPrincipal,
    s: SessionDep,
    start: str | None = None,
    end: str | None = None,
    level: float = Query(0.99, gt=0.5, lt=1),
    window: int = Query(24, ge=1, le=5000),
) -> dict[str, Any]:
    return _out(
        service.series_tail_risk(
            s,
            series_id,
            to_ms(start) if start else None,
            to_ms(end) if end else None,
            level=level,
            window_bars=window,
        )
    )


class MfpIn(BaseModel):
    api_key: SecretStr | None = Field(
        default=None,
        description="MyFundedPerps API key (fp_test_ or fp_live_; Read Only is enough). Used for this request "
        "only, never stored or logged.",
    )


@router.post("/mfp/snapshot", summary="Live MyFundedPerps account snapshot and rules (read-only API)")
def mfp_snapshot(body: MfpIn, _: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    key = body.api_key or services.settings.mfp_api_key
    if key is None:
        raise ValidationFailed("provide a MyFundedPerps API key (fp_test_ or fp_live_)")
    out = mfp_api.snapshot(key.get_secret_value())
    out.update(
        status="observed",
        retrieved_at=now_ms(),
        source="MyFundedPerps REST API (GET only); rules mapped from the account's requirements and trading policy",
    )
    return out


class MfpHistoryIn(MfpIn):
    account_id: str | None = Field(default=None, description="defaults to the first active account of the key")
    risk_amount: float | None = Field(default=None, gt=0, description="1 R in USD for trades without a stop")


@router.post("/mfp/history", summary="Your trading history from the MyFundedPerps API: trades, costs, rules, odds")
def mfp_history_route(body: MfpHistoryIn, _: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    key = body.api_key or services.settings.mfp_api_key
    if key is None:
        raise ValidationFailed("provide a MyFundedPerps API key (fp_test_ or fp_live_)")
    client = mfp_api.MfpClient(key.get_secret_value())
    try:
        out = mfp_history.history(client, body.account_id, risk_amount=body.risk_amount)
    finally:
        client.close()
    out.update(environment=client.environment, retrieved_at=now_ms(), method_id=mfp_history.HISTORY.id)
    return out


class SizingIn(BaseModel):
    equity: float = Field(gt=0)
    risk_fraction: float = Field(gt=0, lt=1)
    stop_distance_pct: float = Field(gt=0, lt=1)
    price: float = Field(gt=0)
    target_vol: float | None = Field(default=None, gt=0)
    asset_vol: float | None = Field(default=None, gt=0)


@router.post("/position-size", response_model=ResultEnvelope, summary="Position sizing research")
def position_size(body: SizingIn, _: ReadPrincipal) -> dict[str, Any]:
    return _out(
        service.sizing(
            body.equity,
            risk_fraction=body.risk_fraction,
            stop_distance_pct=body.stop_distance_pct,
            price=body.price,
            target_vol=body.target_vol,
            asset_vol=body.asset_vol,
        )
    )


# --------------------------------------------------------------------------- accounts
class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(hyperliquid|csv|manual)$")
    starting_balance: float = Field(gt=0)
    address: str | None = None
    rule_profile_id: str | None = None


def _account_out(a: TradingAccount) -> dict[str, Any]:
    return {
        "id": a.id,
        "name": a.name,
        "kind": a.kind,
        "address": a.address,
        "starting_balance": a.starting_balance,
        "rule_profile_id": a.rule_profile_id,
        "synced_at": a.synced_at,
        "created_at": a.created_at,
        "last_state": (a.meta or {}).get("last_state"),
    }


@router.get("/accounts", summary="Your read-only accounts")
def list_accounts(principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    from sqlalchemy import select

    rows = s.scalars(select(TradingAccount).where(TradingAccount.owner_id == principal.user_id))
    return {"items": [_account_out(a) for a in rows]}


@router.post("/accounts", summary="Register a read-only account (Hyperliquid address, CSV or manual)")
def create_account(body: AccountIn, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    acc = service.create_account(
        s,
        name=body.name,
        kind=body.kind,
        starting_balance=body.starting_balance,
        user_id=principal.user_id,
        address=body.address,
        rule_profile_id=body.rule_profile_id,
    )
    return _account_out(acc)


@router.post(
    "/accounts/{account_id}/sync",
    response_model=JobRef,
    status_code=202,
    summary="Sync a Hyperliquid account (public read-only endpoints)",
)
def sync_account(
    account_id: str,
    principal: ResearchPrincipal,
    s: SessionDep,
    services: ServicesDep,
    days: int = Query(30, ge=1, le=365),
) -> JobRef:
    acc = service.get_account(s, account_id, principal.user_id)
    if acc.kind != "hyperliquid":
        raise ValidationFailed("only hyperliquid accounts can be synced")
    job = services.queue.enqueue(
        "risk.sync_hyperliquid", {"account_id": account_id, "days": days}, owner_id=principal.user_id, session=s
    )
    return JobRef(job_id=job.id, status=job.status, poll=f"/api/v1/jobs/{job.id}")


@router.post("/accounts/{account_id}/statement", summary="Upload a CSV trade statement")
async def upload_statement(
    account_id: str,
    principal: ResearchPrincipal,
    s: SessionDep,
    file: UploadFile = File(...),
    source_timezone: str | None = Form(None),
) -> dict[str, Any]:
    acc = service.get_account(s, account_id, principal.user_id)
    raw = await file.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        raise ValidationFailed("statement too large (max 10 MB)")
    fills = parse_statement_csv(raw.decode("utf-8-sig"), source_timezone=source_timezone)
    return {"new_fills": service.store_fills(s, acc, fills), "total_parsed": len(fills)}


@router.get("/accounts/{account_id}/report", response_model=ResultEnvelope, summary="Account risk + compliance")
def account_report(account_id: str, principal: ResearchPrincipal, s: SessionDep) -> dict[str, Any]:
    acc = service.get_account(s, account_id, principal.user_id)
    return _out(service.account_report(s, acc, principal.user_id))
