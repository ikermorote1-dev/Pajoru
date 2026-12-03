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
    if not service.builtins_present(s):  # a database that was never seeded (start-up seeds it)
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


def _mfp_key(given: SecretStr | None, principal: Any, services: Any) -> str:
    """The caller's own key, or the server's configured key for administrators only.

    The server key (``NEXUS_MFP_API_KEY``) belongs to whoever runs the deployment; on a shared or public
    instance other visitors must not read that account, so only administrators may fall back to it.
    """
    from nexus.core.security import Scope
    from nexus.risk import mfp_connections

    if given is not None:
        value = given.get_secret_value().strip()
        return mfp_connections.resolve(value) if mfp_connections.is_token(value) else value
    if services.settings.mfp_api_key is not None and Scope.ADMIN in principal.scopes:
        return str(services.settings.mfp_api_key.get_secret_value())
    raise ValidationFailed("provide a MyFundedPerps API key (fp_test_ or fp_live_)")


class MfpConnectIn(BaseModel):
    api_key: SecretStr


class MfpTokenIn(BaseModel):
    connection: str = Field(min_length=5, max_length=128)


@router.post("/mfp/connect", summary="Hold a MyFundedPerps API key on the server; returns a connection token")
def mfp_connect(body: MfpConnectIn, _: ReadPrincipal) -> dict[str, Any]:
    """Check the key with one read, keep it in server memory and return an opaque, expiring token.

    The browser sends the key once and then only the token, as the developer guide asks ("keep keys
    server-side"). A key that MyFundedPerps rejects is not kept.
    """
    from nexus.risk import mfp_connections

    key = body.api_key.get_secret_value().strip()
    if mfp_api.is_demo(key):
        key = mfp_api.DEMO_KEY
    client = mfp_api.MfpClient(key)
    try:
        accounts = client.accounts()
    finally:
        client.close()
    return {
        "connection": mfp_connections.hold(key, client.environment),
        "environment": client.environment,
        "accounts": len(accounts),
        "expires_after_idle_s": int(mfp_connections.TTL_S),
        "demo_recorded_at": client.recorded_at,
        "notice": mfp_api.BETA_NOTICE,
    }


@router.post("/mfp/disconnect", summary="Forget a held MyFundedPerps API key")
def mfp_disconnect(body: MfpTokenIn, _: ReadPrincipal) -> dict[str, Any]:
    from nexus.risk import mfp_connections

    return {"dropped": mfp_connections.drop(body.connection)}


@router.post("/mfp/snapshot", summary="Live MyFundedPerps account snapshot and rules (read-only API)")
def mfp_snapshot(body: MfpIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    out = mfp_api.snapshot(_mfp_key(body.api_key, principal, services))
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
def mfp_history_route(body: MfpHistoryIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    client = mfp_api.MfpClient(_mfp_key(body.api_key, principal, services))
    try:
        out = mfp_history.history(client, body.account_id, risk_amount=body.risk_amount)
    finally:
        client.close()
    out.update(environment=client.environment, retrieved_at=now_ms(), method_id=mfp_history.HISTORY.id)
    return out


@router.post("/mfp/desk", summary="Desk analytics: P&L, fill activity, recent fills, market ranking, edge drift")
def mfp_desk_route(body: MfpHistoryIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    """Everything below the live breach panels on the Desk, from one shared, budget-paced account read."""
    from nexus.risk import desk_analytics
    from nexus.risk.trader_card import mask_account_number

    client = mfp_api.MfpClient(_mfp_key(body.api_key, principal, services))
    try:
        data = mfp_history.load_account(client, body.account_id, risk_amount=body.risk_amount)
    finally:
        client.close()
    out = desk_analytics.desk_analytics(data, now_ms=client.recorded_at or now_ms())
    out.update(
        environment=client.environment,
        account_number=mask_account_number(data.account.get("account_number")),
        retrieved_at=client.recorded_at or now_ms(),
        demo_recorded_at=client.recorded_at,
        rules={
            "target": data.params.profit_target_pct,
            "drawdown": data.params.max_drawdown_pct,
            "daily_loss": data.params.daily_loss_pct,
        },
    )
    return out


class PositionIn(BaseModel):
    win_rate: float | None = Field(default=None, gt=0, lt=1, description="manual point: share of winning trades")
    payoff: float | None = Field(default=None, gt=0, le=50, description="manual point: average win ÷ average loss")
    r_multiples: list[float] | None = Field(
        default=None, min_length=1, max_length=20_000, description="trades in R (e.g. a Bot Lab test period)"
    )
    costs_in_trades: bool = Field(default=True, description="R-multiples already include commission and swap")
    source: str | None = Field(default=None, max_length=40)


class PassMapIn(BaseModel):
    profile_id: str | None = "mfp-signature"
    params: dict[str, Any] | None = None
    account_size: float | None = Field(default=None, gt=0)
    risk_per_trade: float = Field(
        default=0.005, gt=0, le=0.1, description="1 unit on the map, as a share of the account"
    )
    trades_per_day: float = Field(default=3.0, gt=0, le=100)
    use_observed_frequency: bool = Field(
        default=True, description="with a MyFundedPerps account, use its own trades per day"
    )
    poisson_trades: bool = True
    stop_distance_pct: float = Field(default=0.01, gt=0, lt=1)
    hold_hours: float = Field(default=4.0, ge=0, le=8760)
    win_rates: list[float] | None = Field(default=None, min_length=3, max_length=41)
    payoffs: list[float] | None = Field(default=None, min_length=3, max_length=41)
    target_p_pass: float = Field(default=0.5, ge=0.05, le=0.95)
    n_paths: int = Field(default=800, ge=100, le=4000, description="simulated evaluations per cell")
    max_days: int = Field(
        default=90, ge=1, le=365, description="trading days simulated; later passes count as unresolved"
    )
    seed: int = Field(default=0, ge=0)
    position: PositionIn | None = None
    mfp: MfpHistoryIn | None = Field(default=None, description="place your MyFundedPerps account on the map")


@router.post("/pass-map", response_model=ResultEnvelope, summary="Pass Map: odds of passing over win rate × payoff")
def pass_map_route(body: PassMapIn, principal: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    from nexus.risk import pass_map

    win_rates = tuple(body.win_rates or pass_map.DEFAULT_WIN_RATES)
    payoffs = tuple(body.payoffs or pass_map.DEFAULT_PAYOFFS)
    if len(win_rates) * len(payoffs) * body.n_paths > services.settings.max_mc_paths * 20:
        raise ValidationFailed("cells × paths exceeds the per-request limit; use fewer cells or paths")
    pos = body.position
    if pos is not None and body.mfp is not None:
        raise ValidationFailed("give either a position or a MyFundedPerps account, not both")
    r_multiples: list[float] | None = None
    point: tuple[float, float] | None = None
    costs_in_trades = False
    source: str | None = None
    tpd = body.trades_per_day
    account: dict[str, Any] | None = None
    if body.mfp is not None:
        client = mfp_api.MfpClient(_mfp_key(body.mfp.api_key, principal, services))
        try:
            sample = mfp_history.trade_sample(client, body.mfp.account_id, risk_amount=body.mfp.risk_amount)
        finally:
            client.close()
        params = sample["params"]
        r_multiples, costs_in_trades, source = sample["r_multiples"], True, "myfundedperps"
        if body.use_observed_frequency and sample["trades_per_day"]:
            tpd = round(float(sample["trades_per_day"]), 3)
        account = {
            "environment": client.environment,
            "account_number": sample["account_number"],
            "trades": sample["trades"],
            "trades_per_day": sample["trades_per_day"],
            "r_basis_without_stop": sample["r_basis_without_stop"],
            "rules_from_account": True,
        }
    else:
        params, _ = service.resolve_params(s, body.profile_id, body.params, principal.user_id, body.account_size)
        if pos is not None:
            if pos.r_multiples is not None:
                if pos.win_rate is not None or pos.payoff is not None:
                    raise ValidationFailed("give either R-multiples or a manual win rate and payoff")
                r_multiples, costs_in_trades = pos.r_multiples, pos.costs_in_trades
            elif pos.win_rate is not None and pos.payoff is not None:
                point = (pos.win_rate, pos.payoff)
            else:
                raise ValidationFailed("a position needs R-multiples, or both a win rate and a payoff")
            source = pos.source
    res = pass_map.pass_map(
        params,
        risk_per_trade=body.risk_per_trade,
        trades_per_day=tpd,
        poisson_trades=body.poisson_trades,
        stop_distance_pct=body.stop_distance_pct,
        hold_hours=body.hold_hours,
        win_rates=win_rates,
        payoffs=payoffs,
        target_p_pass=body.target_p_pass,
        n_paths=body.n_paths,
        max_days=body.max_days,
        seed=body.seed,
        r_multiples=r_multiples,
        point=point,
        costs_in_trades=costs_in_trades,
        source=source,
    )
    out = _out(res)
    if account is not None:
        out["value"]["account"] = account
    return out


@router.get("/policy/robustness", summary="Risk policy against a fixed risk when the edge is only estimated")
def policy_robustness(_: ReadPrincipal) -> dict[str, Any]:
    import json
    from pathlib import Path

    from nexus.core.errors import NotFound

    path = Path(__file__).resolve().parents[2] / "risk" / "data" / "policy_robustness.json"
    if not path.exists():
        raise NotFound("no robustness report in this build; run `nexus policy-robustness`")
    report: dict[str, Any] = json.loads(path.read_text())
    return report


class PolicyNowIn(BaseModel):
    equity_pct: float = Field(ge=-0.5, le=0.5, description="equity vs the starting balance, e.g. -0.012")
    day_pnl_pct: float = Field(ge=-0.5, le=0.5, description="today's result vs the starting balance")
    trades_left_today: int | None = Field(default=None, ge=1, le=10)


class PolicyIn(BaseModel):
    profile_id: str | None = "mfp-signature"
    params: dict[str, Any] | None = None
    account_size: float | None = Field(default=None, gt=0)
    win_rate: float | None = Field(default=0.42, gt=0, lt=1)
    payoff: float | None = Field(default=1.8, gt=0, le=20)
    r_multiples: list[float] | None = Field(default=None, min_length=10, max_length=20_000)
    costs_in_trades: bool = Field(default=True, description="R-multiples already include commission and swap")
    trades_per_day: int = Field(default=3, ge=1, le=10, description="trade opportunities a day; any can be skipped")
    days: int = Field(default=30, ge=1, le=120, description="days you give yourself to pass")
    stop_distance_pct: float = Field(default=0.01, ge=0.0005, le=0.5)
    hold_hours: float = Field(default=4.0, ge=0, le=720)
    n_paths: int = Field(default=20_000, ge=1_000, le=50_000)
    seed: int = Field(default=0, ge=0)
    now: PolicyNowIn | None = Field(default=None, description="where the account stands now (manual)")
    mfp: MfpHistoryIn | None = Field(default=None, description="read rules, trades and today's state from the API")
    show_account_number: bool = Field(default=False, description="show the full account number in the response")


@router.post(
    "/policy",
    response_model=ResultEnvelope,
    summary="Risk policy: the risk per trade that maximises the chance of passing",
)
def policy_route(body: PolicyIn, principal: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    from nexus.risk import sizing

    params, outcomes, costs_in, now, account, source = _policy_inputs(body, principal, s, services)
    res = sizing.optimal_sizing(
        params,
        outcomes,
        trades_per_day=body.trades_per_day,
        days=body.days,
        stop_distance_pct=body.stop_distance_pct,
        hold_hours=body.hold_hours,
        costs_in_outcomes=costs_in,
        now=now,
        n_paths=body.n_paths,
        seed=body.seed,
        source=source,
    )
    out = _out(res)
    if account is not None:
        out["value"]["account"] = account
    return out


def _policy_inputs(
    body: PolicyIn, principal: Any, s: Any, services: Any
) -> tuple[Any, Any, bool, dict[str, float] | None, dict[str, Any] | None, str | None]:
    """Rules, trade outcomes, today's state and the account summary the policy is solved from."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from nexus.risk import sizing
    from nexus.risk.trader_card import mask_account_number

    account: dict[str, Any] | None = None
    now: dict[str, float] | None = None
    blended: Any = None  # sizing.Outcomes from own trades topped up with the assumed edge
    r_multiples, costs_in = body.r_multiples, body.costs_in_trades
    source: str | None = "r_multiples" if r_multiples else "manual"
    if body.mfp is not None:
        if body.r_multiples is not None or body.now is not None:
            raise ValidationFailed("with a MyFundedPerps account, trades and state come from the account")
        client = mfp_api.MfpClient(_mfp_key(body.mfp.api_key, principal, services))
        try:
            data = mfp_history.load_account(client, body.mfp.account_id, risk_amount=body.mfp.risk_amount)
        except Exception:
            client.close()
            raise
        params = data.params
        start = float(data.account["starting_balance"])
        risk = data.account.get("risk") or {}
        own_r = [float(t.r) for t in data.trades if t.r is not None]
        equity = risk.get("equity")
        number = data.account.get("account_number")
        try:
            summary = client.account_summary()
        except Exception:  # costs are a bonus: never fail the policy over them
            summary = {}
        finally:
            client.close()
        # trades opened since today's reset count against today's trade budget
        tz = ZoneInfo(params.daily_reset_timezone)
        local = datetime.fromtimestamp(now_ms() / 1000, tz)
        day_start = local.replace(hour=params.daily_reset_hour, minute=0, second=0, microsecond=0)
        if day_start > local:
            day_start -= timedelta(days=1)
        today = sum(1 for t in data.trades if t.opened_at >= day_start.timestamp() * 1000)
        account = {
            "environment": client.environment,
            "account_number": number if body.show_account_number else mask_account_number(number),
            "trades_today": today,
            "funding": {
                "challenge_price": ((data.account.get("costs") or {}).get("paid") or {}).get("total"),
                "spent_all_accounts": ((summary.get("costs") or {}).get("net") or {}).get("total"),
                "payouts_all_accounts": (summary.get("payouts_received") or {}).get("total"),
                "accounts": summary.get("account_count"),
            },
            "trades": len(own_r),
            "uses_own_trades": len(own_r) >= sizing.MIN_OWN_TRADES,
            "equity": equity,
            "daily_loss_floor": risk.get("daily_loss_floor"),
        }
        if len(own_r) >= sizing.MIN_OWN_TRADES:
            r_multiples, costs_in, source = own_r, True, "myfundedperps"
        else:
            r_multiples, source = None, "manual"
            if own_r and body.win_rate is not None and body.payoff is not None:
                # fewer than 20 trades: the account's own trades, topped up to 20 with the assumed edge
                fee = sizing.cost_r(params, body.stop_distance_pct, body.hold_hours)
                prior = sizing.binary_outcomes(body.win_rate, body.payoff)
                prior = sizing.Outcomes(r=prior.r - fee, p=prior.p)
                try:
                    blended = sizing.blend_outcomes(own_r, prior)
                except ValidationFailed as exc:
                    account["own_trades_unusable"] = str(exc)
                else:
                    costs_in, source = True, "myfundedperps+assumed"
                    account["assumed_trades"] = sizing.MIN_OWN_TRADES - len(own_r)
                    account["own_expectancy_r"] = float(np.mean(own_r))
        if equity is not None:
            x = (float(equity) - start) / start
            floor = risk.get("daily_loss_floor")
            if params.daily_loss_pct and floor is not None:
                day_start_rel = (float(floor) + params.daily_loss_pct * start - start) / start
            else:
                day_start_rel = x
            now = {
                "equity_rel": x,
                "day_start_rel": day_start_rel,
                "trades_left_today": max(1, body.trades_per_day - today),
            }
    else:
        params, _ = service.resolve_params(s, body.profile_id, body.params, principal.user_id, body.account_size)
        if body.now is not None:
            now = {
                "equity_rel": body.now.equity_pct,
                "day_start_rel": body.now.equity_pct - body.now.day_pnl_pct,
                **({"trades_left_today": body.now.trades_left_today} if body.now.trades_left_today else {}),
            }
    outcomes = blended
    if r_multiples is not None:
        try:
            outcomes = sizing.outcomes_from_r(r_multiples)
        except ValidationFailed as exc:
            if account is None:
                raise
            # the account's trades cannot be used (e.g. trades without a stop give extreme R): fall back
            account["uses_own_trades"] = False
            account["own_trades_unusable"] = str(exc)
            source = "manual"
    if outcomes is None:
        if body.win_rate is None or body.payoff is None:
            raise ValidationFailed("give a win rate and payoff, or R-multiples")
        outcomes = sizing.binary_outcomes(body.win_rate, body.payoff)
        costs_in = False
    return params, outcomes, bool(costs_in), now, account, source


class ReplayIn(MfpHistoryIn):
    win_rate: float = Field(default=0.42, gt=0, lt=1, description="assumed edge while under 20 trades")
    payoff: float = Field(default=1.8, gt=0, le=20)
    trades_per_day: int = Field(default=3, ge=1, le=10)
    stop_distance_pct: float = Field(default=0.01, ge=0.0005, le=0.5)
    hold_hours: float = Field(default=4.0, ge=0, le=720)
    show_account_number: bool = False


@router.post(
    "/policy/replay",
    response_model=ResultEnvelope,
    summary="Replay a MyFundedPerps account with the risk the policy would have advised before each trade",
)
def policy_replay_route(body: ReplayIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    from nexus.risk import mfp_api, mfp_history
    from nexus.risk.replay import replay
    from nexus.risk.trader_card import mask_account_number

    client = mfp_api.MfpClient(_mfp_key(body.api_key, principal, services))
    try:
        data = mfp_history.load_account(client, body.account_id, risk_amount=body.risk_amount)
    finally:
        client.close()
    res = replay(
        data.trades,
        data.params,
        starting_balance=float(data.account["starting_balance"]),
        win_rate=body.win_rate,
        payoff=body.payoff,
        trades_per_day=body.trades_per_day,
        stop_distance_pct=body.stop_distance_pct,
        hold_hours=body.hold_hours,
    )
    out = _out(res)
    number = data.account.get("account_number")
    out["value"]["account"] = {
        "environment": client.environment,
        "account_number": number if body.show_account_number else mask_account_number(number),
        "status": data.account.get("status"),
    }
    return out


class CardIn(MfpHistoryIn):
    show_account_number: bool = Field(default=False, description="show the full account number on the card")


def _card(body: CardIn, principal: Any, services: Any) -> dict[str, Any]:
    from nexus.risk import trader_card

    client = mfp_api.MfpClient(_mfp_key(body.api_key, principal, services))
    try:
        return trader_card.build_card(
            client,
            body.account_id,
            risk_amount=body.risk_amount,
            show_account_number=body.show_account_number,
        )
    finally:
        client.close()


@router.post("/mfp/card", summary="Trader Card: a shareable summary of your MyFundedPerps account (read-only API)")
def mfp_card(body: CardIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    return _card(body, principal, services)


@router.post("/mfp/card/publish", summary="Publish your Trader Card at a public link (computed by this server)")
def mfp_card_publish(
    body: CardIn, principal: ResearchPrincipal, s: SessionDep, services: ServicesDep
) -> dict[str, Any]:
    from nexus.db.models import TraderCard

    assert principal.user_id is not None
    if body.api_key is None:
        # the server's own key is the operator's account: never let a caller publish it at a public link
        raise ValidationFailed("publishing needs your own MyFundedPerps API key (fp_test_ or fp_live_)")
    if mfp_api.is_demo(_mfp_key(body.api_key, principal, services)):
        raise ValidationFailed("a card from the demo recording cannot be published; connect your own account")
    card = _card(body, principal, services)
    row = TraderCard(
        owner_id=principal.user_id,
        environment=card["environment"],
        fingerprint=card["fingerprint"]["sha256"],
        payload=card,
    )
    s.add(row)
    s.flush()
    return {"id": row.id, "path": f"/card/{row.id}", "created_at": row.created_at, "card": card}


class CopilotOrderIn(BaseModel):
    market_id: str = Field(min_length=3, max_length=80, description="MyFundedPerps market id, e.g. binance|BTCUSDT")
    side: str = Field(pattern="^(buy|sell)$")
    size: float | None = Field(default=None, gt=0, description="size to test; omit to only find the largest size")
    stop: float | None = Field(default=None, gt=0, description="stop price")
    stop_pct: float | None = Field(default=None, gt=0, lt=50, description="stop distance in % of price")
    take: float | None = Field(default=None, gt=0)


class CopilotIn(MfpIn):
    account_id: str | None = None


class WhatIfIn(CopilotIn):
    order: CopilotOrderIn
    target: float = Field(default=0.05, gt=0, lt=1, description="breach probability the size solver must not exceed")


def _copilot(
    body: CopilotIn,
    principal: Any,
    services: Any,
    order: CopilotOrderIn | None,
    target: float,
    lazy_max: bool = False,
) -> dict[str, Any]:
    from nexus.risk import copilot

    return copilot.view(
        _mfp_key(body.api_key, principal, services),
        body.account_id,
        order=(order.model_dump() | ({"lazy_max": True} if lazy_max else {})) if order else None,
        target=target,
        feed=copilot.HyperliquidFeed(services.settings.hyperliquid_api_url),
    )


@router.post("/mfp/copilot", summary="Risk Copilot: live probability of touching the loss floor before the reset")
def mfp_copilot(body: CopilotIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    return _copilot(body, principal, services, None, 0.05)


@router.post("/mfp/copilot/what-if", summary="Risk Copilot: test an order and find the largest size under a target")
def mfp_copilot_what_if(body: WhatIfIn, principal: ReadPrincipal, services: ServicesDep) -> dict[str, Any]:
    return _copilot(body, principal, services, body.order, body.target)


class GateOrderIn(CopilotOrderIn):
    size: float = Field(gt=0, description="size you are about to send")


class GateIn(CopilotIn):
    order: GateOrderIn
    breach_limit: float = Field(
        default=0.05, gt=0, lt=1, description="largest breach chance before the reset you accept"
    )
    win_rate: float = Field(default=0.42, gt=0, lt=1, description="assumed edge while under 20 trades")
    payoff: float = Field(default=1.8, gt=0, le=20)
    trades_per_day: int = Field(default=3, ge=1, le=10)
    mode: str = Field(default="full", pattern="^(full|limits)$", description="limits: stop, room and breach only")


@router.post("/gate", summary="Pre-trade gate: GO, RESIZE or BLOCK for an order, with the reasons")
def pre_trade_gate(body: GateIn, principal: ReadPrincipal, s: SessionDep, services: ServicesDep) -> dict[str, Any]:
    from nexus.risk import gate

    view = _copilot(body, principal, services, body.order, body.breach_limit, lazy_max=True)
    w = view.get("what_if")
    if not w:
        raise ValidationFailed("no one-minute price history for this market, so the order cannot be simulated")
    pol: dict[str, Any] = {}
    if body.mode != "limits":
        from nexus.risk import sizing

        pin = PolicyIn(
            mfp=MfpHistoryIn(api_key=body.api_key, account_id=body.account_id),
            win_rate=body.win_rate,
            payoff=body.payoff,
            trades_per_day=body.trades_per_day,
            days=30,
        )
        params, outcomes, costs_in, state, acc_in, _src = _policy_inputs(pin, principal, s, services)
        # the advice for this trade only: one solve, without the comparison simulations of /policy
        pol = sizing.advise_now(
            params,
            outcomes,
            trades_per_day=pin.trades_per_day,
            days=pin.days,
            stop_distance_pct=pin.stop_distance_pct,
            hold_hours=pin.hold_hours,
            costs_in_outcomes=costs_in,
            now=state,
        )
        pol["account"] = acc_in or {}
    now = pol.get("now") or {}
    acc = pol.get("account") or {}
    result = gate.verdict(
        size=body.order.size,
        loss_at_stop=w.get("loss_at_stop"),
        room=float(view["account"]["room"]),
        p_without=float(w["p_without"]),
        p_with_order=w.get("p_with_order"),
        max_size=w.get("max_size"),
        breach_limit=body.breach_limit,
        policy_state=now.get("state"),
        policy_risk_usd=now.get("risk_usd"),
        edge_after_costs_r=pol.get("expectancy_after_costs_r"),
        own_trades=int(acc.get("trades") or 0),
        assumed_trades=int(acc.get("assumed_trades") or 0),
    )
    return {
        "status": "simulated",
        "method_id": "risk.pre_trade_gate",
        "gate": result,
        "order": {k: w.get(k) for k in ("market_id", "side", "price", "stop", "take")} | {"size": body.order.size},
        "breach": {
            "limit": body.breach_limit,
            "p_without": w["p_without"],
            "p_with_order": w.get("p_with_order"),
            "max_size": w.get("max_size"),
        },
        "policy": {
            "state": now.get("state"),
            "risk": now.get("risk"),
            "risk_usd": now.get("risk_usd"),
            "edge_after_costs_r": pol.get("expectancy_after_costs_r"),
        },
        "account": {
            "environment": view.get("environment"),
            "room": view["account"]["room"],
            "minutes_to_reset": view["account"]["minutes_to_reset"],
            "demo_recorded_at": view.get("demo_recorded_at"),
        },
        "warnings": [
            "Simulated: a check of the order against your limits and the policy, not a forecast of the trade."
        ],
    }


@router.get("/copilot/calibration", summary="Out-of-sample calibration report of the Risk Copilot")
def copilot_calibration(_: ReadPrincipal) -> dict[str, Any]:
    import json
    from importlib import resources

    from nexus.core.errors import NotFound

    path = resources.files("nexus.risk").joinpath("data/breach_calibration.json")
    if not path.is_file():
        raise NotFound("no calibration report in this build; run `nexus calibrate-breach`")
    report: dict[str, Any] = json.loads(path.read_text())
    report.pop("rows", None)
    return report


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
