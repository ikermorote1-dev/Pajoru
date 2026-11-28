"""Risk Intelligence service (System 06)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nexus.butterfly.prop_challenge import TradeModel, simulate_challenge
from nexus.core.epistemics import MethodCard, Result, Status, Uncertainty, register
from nexus.core.errors import NotFound, PermissionDenied, ValidationFailed
from nexus.core.serialize import jsonable, series_points
from nexus.core.timeutil import DAY_MS, now_ms, periods_per_year
from nexus.data.access import load_window
from nexus.db.models import AccountEquity, AccountFill, RuleProfile, TradingAccount
from nexus.risk import metrics
from nexus.risk.accounts import Fill, equity_from_fills
from nexus.risk.profiles import BUILTIN_PROFILES, LEGACY_PROFILE_IDS
from nexus.risk.rules import RuleParams, evaluate, health_score

SYSTEM = "risk_intelligence"
RULES = register(
    MethodCard(
        id="risk.rule_compliance",
        name="Prop-firm rule compliance",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Deterministic evaluation of equity observations against drawdown, daily-loss, target, time and "
        "consistency rules, with the distance to every limit at the last observation.",
        assumptions=(
            "Equity observations are frequent enough to capture intraday lows; sparse observations "
            "can miss a breach that happened between them.",
        ),
        limitations=(
            "Rule definitions differ between firms; profiles marked unverified must be checked against "
            "the firm's current terms.",
        ),
    )
)
DRAWDOWN = register(
    MethodCard(
        id="risk.drawdown",
        name="Drawdown analysis",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Running-peak drawdown, worst episodes with peak/trough/recovery times, time under water.",
    )
)
TAIL = register(
    MethodCard(
        id="risk.tail",
        name="Value-at-Risk and Expected Shortfall",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="Historical, Gaussian and Cornish–Fisher VaR; historical and Gaussian ES; bootstrap interval for "
        "historical VaR; worst historical windows.",
        assumptions=("Past return distribution is informative about future losses.",),
        limitations=(
            "VaR says nothing about the size of losses beyond it; ES does, but is noisier.",
            "Volatility clustering makes unconditional VaR too low in stressed regimes.",
        ),
        references=("Jorion (2006) Value at Risk", "Cornish & Fisher (1938)"),
    )
)
PROP_SIM = register(
    MethodCard(
        id="risk.prop_challenge",
        name="Prop Challenge Simulator",
        system=SYSTEM,
        status=Status.SIMULATED,
        summary="Monte Carlo of an evaluation account under a rule profile: per-trade outcomes from a parametric "
        "win/loss model or the user's own R-multiples, fixed-dollar risk per trade, commission per fill, "
        "drawdown and daily-loss checks after every trade.",
        assumptions=(
            "Trade outcomes are independent and identically distributed.",
            "Risk per trade is fixed in dollars; stops are honoured without slippage.",
            "Trades per day follow a Poisson distribution (or a fixed count).",
        ),
        limitations=(
            "Results are only as good as the assumed edge: a positive expectancy in the model is an input, "
            "not a finding.",
            "Real outcomes are serially dependent (streaks, regime changes, behavioural tilt).",
            "The number of winning trades needed to reach the target is an integer, so P(pass) can jump "
            "between neighbouring risk levels and need not be monotonic in risk per trade.",
        ),
        references=("Feller (1968) gambler's ruin",),
    )
)
SIZING = register(
    MethodCard(
        id="risk.sizing",
        name="Position sizing research",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Fixed-fractional size from stop distance, volatility-target leverage, Kelly fraction with a "
        "bootstrap interval.",
        limitations=("Full Kelly is extremely sensitive to estimation error; the interval shows how wide it is.",),
    )
)


# --------------------------------------------------------------------------- profiles
def profiles(s: Session, user_id: str | None) -> list[dict[str, Any]]:
    stmt = select(RuleProfile).where(or_(RuleProfile.builtin.is_(True), RuleProfile.owner_id == user_id))
    rows = list(s.scalars(stmt.order_by(RuleProfile.builtin.desc(), RuleProfile.name)))
    return [profile_out(r) for r in rows]


def profile_out(r: RuleProfile) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "firm": r.firm,
        "verified": r.verified,
        "builtin": r.builtin,
        "params": r.params,
        "source": r.source,
    }


def ensure_builtin_profiles(s: Session) -> None:
    for legacy in LEGACY_PROFILE_IDS:  # superseded built-ins; their ids keep resolving (see get_profile)
        stale = s.get(RuleProfile, legacy)
        if stale is not None and stale.builtin:
            s.delete(stale)
    for p in BUILTIN_PROFILES:
        row = s.get(RuleProfile, p["id"])
        if row is None:
            s.add(
                RuleProfile(
                    id=p["id"],
                    name=p["name"],
                    firm=p["firm"],
                    params=p["params"],
                    source=p["source"],
                    verified=p["verified"],
                    builtin=True,
                )
            )
        else:
            row.name, row.firm, row.params, row.source, row.verified = (
                p["name"],
                p["firm"],
                p["params"],
                p["source"],
                p["verified"],
            )
    s.flush()


BUILTIN_IDS = frozenset(p["id"] for p in BUILTIN_PROFILES)


def seed_builtin_profiles(db: Any) -> None:
    """Write the built-in profiles once, at start-up. Several processes may start together: a duplicate insert
    from a concurrent seeder is harmless (its rows are identical), so it is rolled back and ignored."""
    from sqlalchemy.exc import IntegrityError

    try:
        with db.session() as s:
            ensure_builtin_profiles(s)
    except IntegrityError:
        pass


def builtins_present(s: Session) -> bool:
    rows = s.scalars(select(RuleProfile.id).where(RuleProfile.builtin.is_(True))).all()
    return set(rows) >= BUILTIN_IDS


def get_profile(s: Session, profile_id: str, user_id: str | None) -> RuleProfile:
    """Read-only lookup; the built-ins are written at start-up (and here only if a database was never seeded)."""
    pid = LEGACY_PROFILE_IDS.get(profile_id, profile_id)
    row = s.get(RuleProfile, pid)
    if row is None and pid in BUILTIN_IDS:
        ensure_builtin_profiles(s)
        row = s.get(RuleProfile, pid)
    if row is None or (not row.builtin and row.owner_id != user_id):
        raise NotFound("rule profile not found")
    return row


def create_profile(
    s: Session, name: str, params: RuleParams, user_id: str | None, firm: str | None, source: dict[str, Any]
) -> RuleProfile:
    row = RuleProfile(
        owner_id=user_id,
        name=name,
        firm=firm,
        params=params.model_dump(),
        source=source,
        verified=False,
        builtin=False,
    )
    s.add(row)
    s.flush()
    return row


def resolve_params(
    s: Session,
    profile_id: str | None,
    params: dict[str, Any] | None,
    user_id: str | None,
    account_size: float | None = None,
) -> tuple[RuleParams, RuleProfile | None]:
    profile = None
    if profile_id:
        profile = get_profile(s, profile_id, user_id)
        merged = dict(profile.params)
    elif params:
        merged = {}
    else:
        raise ValidationFailed("provide profile_id or params")
    merged.update(params or {})
    if account_size is not None:
        merged["account_size"] = account_size
    return RuleParams(**merged), profile


def _profile_warnings(profile: RuleProfile | None) -> list[str]:
    if profile is not None and not profile.verified:
        return [
            f"rule profile '{profile.name}' is NOT verified with the firm; values come from "
            f"{', '.join(profile.source.get('sources', ['user input'])[:1])} — confirm current rules"
        ]
    return []


# --------------------------------------------------------------------------- equity analysis
def analyze_equity(
    ts: np.ndarray,
    equity: np.ndarray,
    params: RuleParams,
    *,
    fills: list[Fill] | None = None,
    profile: RuleProfile | None = None,
    level: float = 0.99,
) -> dict[str, Any]:
    order = np.argsort(ts)
    ts, equity = ts[order], equity[order]
    ev = evaluate(params, ts, equity, fill_ts=np.array([f.ts for f in fills]) if fills else None)
    dd = metrics.drawdowns(ts, equity)
    daily_pnl = np.array([d["pnl"] for d in ev.daily_pnl])
    typical = float(np.std(daily_pnl, ddof=1)) if len(daily_pnl) > 2 else None
    health = health_score(ev, params, typical)
    rets = np.diff(np.log(equity))
    rets = rets[rets != 0]
    tail = None
    if len(rets) >= 30:
        tr = metrics.tail_risk(rets, level, bootstrap=300)
        tail = {
            **jsonable(tr),
            "as_amount_of_current_equity": {
                "historical_var": tr.historical_var * float(equity[-1]),
                "historical_es": tr.historical_es * float(equity[-1]),
            },
        }
    fee_block = None
    if fills:
        fee_block = metrics.fee_analysis(
            np.array([f.notional for f in fills]),
            np.array([f.fee for f in fills]),
            np.array([f.realized_pnl for f in fills]),
        )
        fee_block["commission_model_rate_per_fill"] = params.commission_rate_per_fill
        fee_block["model_fees_at_profile_rate"] = float(
            sum(f.notional for f in fills) * params.commission_rate_per_fill
        )
    return {
        "compliance": {
            "status": ev.status,
            "breaches": [jsonable(b) for b in ev.breaches],
            "passed_at": ev.passed_at,
            "target_equity": ev.target_equity,
            "progress_to_target": ev.progress_to_target,
            "trading_days": ev.trading_days,
            "distance": ev.distance,
            "consistency": ev.consistency,
            "daily_pnl": ev.daily_pnl[-60:],
        },
        "health": health,
        "drawdown": {k: v for k, v in jsonable(dd).items() if k != "drawdown_series"},
        "tail_risk": tail,
        "fees": fee_block,
        "series": {
            "equity": series_points(ts, equity.astype(np.float64)),
            "max_drawdown_floor": series_points(ts, ev.floors["max_drawdown"]),
            "daily_loss_floor": series_points(ts, ev.floors["daily_loss"]),
            "drawdown": series_points(ts, dd.drawdown_series),
        },
        "params": params.model_dump(),
        "profile": profile_out(profile) if profile else None,
    }


def equity_report(
    ts: np.ndarray,
    equity: np.ndarray,
    params: RuleParams,
    *,
    fills: list[Fill] | None = None,
    profile: RuleProfile | None = None,
) -> Result[dict[str, Any]]:
    value = analyze_equity(ts, equity, params, fills=fills, profile=profile)
    warnings = _profile_warnings(profile)
    if len(ts) < 50:
        warnings.append("few equity observations: intraday breaches between observations may be missed")
    return RULES.result(
        jsonable(value),
        parameters={"observations": len(ts), "params": params.model_dump()},
        warnings=warnings,
    )


# --------------------------------------------------------------------------- accounts
def create_account(
    s: Session,
    *,
    name: str,
    kind: str,
    starting_balance: float,
    user_id: str | None,
    address: str | None = None,
    rule_profile_id: str | None = None,
) -> TradingAccount:
    if kind not in ("hyperliquid", "csv", "manual"):
        raise ValidationFailed("kind must be hyperliquid, csv or manual")
    if kind == "hyperliquid":
        from nexus.risk.accounts import validate_address

        if not address:
            raise ValidationFailed("hyperliquid accounts need a public wallet address")
        address = validate_address(address)
    if rule_profile_id:
        get_profile(s, rule_profile_id, user_id)
    acc = TradingAccount(
        owner_id=user_id,
        name=name,
        kind=kind,
        address=address,
        starting_balance=starting_balance,
        rule_profile_id=rule_profile_id,
    )
    s.add(acc)
    s.flush()
    return acc


def get_account(s: Session, account_id: str, user_id: str | None) -> TradingAccount:
    acc = s.get(TradingAccount, account_id)
    if acc is None:
        raise NotFound("account not found")
    if acc.owner_id != user_id:
        raise PermissionDenied("not your account")
    return acc


def store_fills(s: Session, acc: TradingAccount, fills: list[Fill]) -> int:
    existing = set(s.scalars(select(AccountFill.external_id).where(AccountFill.account_id == acc.id)))
    n = 0
    for f in fills:
        if f.external_id in existing:
            continue
        s.add(
            AccountFill(
                account_id=acc.id,
                external_id=f.external_id,
                ts=f.ts,
                symbol=f.symbol,
                side=f.side,
                qty=f.qty,
                price=f.price,
                fee=f.fee,
                realized_pnl=f.realized_pnl,
            )
        )
        existing.add(f.external_id)
        n += 1
    s.flush()
    return n


def store_equity(s: Session, acc: TradingAccount, ts: np.ndarray, equity: np.ndarray) -> int:
    have = set(s.scalars(select(AccountEquity.ts).where(AccountEquity.account_id == acc.id)))
    n = 0
    for t, v in zip(ts.tolist(), equity.tolist(), strict=True):
        if int(t) in have:
            continue
        s.add(AccountEquity(account_id=acc.id, ts=int(t), equity=float(v)))
        n += 1
    s.flush()
    return n


def account_fills(s: Session, acc: TradingAccount) -> list[Fill]:
    rows = s.scalars(select(AccountFill).where(AccountFill.account_id == acc.id).order_by(AccountFill.ts))
    return [Fill(r.external_id, r.ts, r.symbol, r.side, r.qty, r.price, r.fee, r.realized_pnl) for r in rows]


def account_report(s: Session, acc: TradingAccount, user_id: str | None) -> Result[dict[str, Any]]:
    fills = account_fills(s, acc)
    eq_rows = list(
        s.scalars(select(AccountEquity).where(AccountEquity.account_id == acc.id).order_by(AccountEquity.ts))
    )
    if eq_rows:
        ts = np.array([r.ts for r in eq_rows], dtype=np.int64)
        equity = np.array([r.equity for r in eq_rows], dtype=np.float64)
    elif fills:
        ts, equity = equity_from_fills(fills, acc.starting_balance)
    else:
        raise ValidationFailed("account has no data yet; sync it or upload a statement")
    params, profile = (
        resolve_params(s, acc.rule_profile_id, None, user_id, acc.starting_balance)
        if acc.rule_profile_id
        else (RuleParams(account_size=acc.starting_balance, max_drawdown_pct=0.1), None)
    )
    res = equity_report(ts, equity, params, fills=fills, profile=profile)
    res.value["account"] = {
        "id": acc.id,
        "name": acc.name,
        "kind": acc.kind,
        "address": acc.address,
        "starting_balance": acc.starting_balance,
        "synced_at": acc.synced_at,
        "fills": len(fills),
        "equity_points": len(eq_rows),
    }
    if not acc.rule_profile_id:
        res.warnings.append("no rule profile attached: a generic 10 % static drawdown is used")
    return res


# --------------------------------------------------------------------------- market tail risk
def series_tail_risk(
    s: Session,
    series_id: int,
    start: int | None,
    end: int | None,
    *,
    level: float = 0.99,
    window_bars: int = 24,
) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=60)
    r = w.bars.log_returns()
    tr = metrics.tail_risk(r, level)
    ppy = periods_per_year(w.resolution)
    value = {
        "tail": jsonable(tr),
        "worst_windows": metrics.worst_windows(w.bars.ts[1:], r, window_bars, 5),
        "worst_bars": metrics.worst_windows(w.bars.ts[1:], r, 1, 5),
        "histogram": metrics.loss_histogram(r),
        "annualised_vol": float(r.std(ddof=1) * math.sqrt(ppy)),
        "window_bars": window_bars,
    }
    return TAIL.result(
        value,
        parameters={"series_id": series_id, "level": level, "window_bars": window_bars, "bars": len(w.bars)},
        snapshots=[w.snapshot.sha256],
        uncertainty=Uncertainty(
            kind="ci",
            level=0.95,
            low=tr.hist_var_ci[0],
            high=tr.hist_var_ci[1],
            note="bootstrap interval of historical VaR",
        ),
        warnings=w.warnings(),
    )


# --------------------------------------------------------------------------- simulator
def prop_challenge(
    params: RuleParams,
    model: TradeModel,
    risk_grid: list[float],
    *,
    n_paths: int,
    max_days: int,
    seed: int,
    profile: RuleProfile | None = None,
) -> Result[dict[str, Any]]:
    outcomes = simulate_challenge(params, model, risk_grid, n_paths=n_paths, max_days=max_days, seed=seed)
    best = max(outcomes, key=lambda o: o.p_pass)
    value = {
        "levels": [jsonable(o) for o in outcomes],
        "best_risk_per_trade": best.risk_per_trade,
        "best_p_pass": best.p_pass,
        "model": jsonable(model),
        "params": params.model_dump(),
        "profile": profile_out(profile) if profile else None,
        "disclaimer": "Simulated scenarios under the stated assumptions; not a prediction of any trader's outcome.",
    }
    warnings = _profile_warnings(profile)
    if model.kind == "parametric" and model.win_rate * model.reward_risk - (1 - model.win_rate) > 0.3:
        warnings.append("assumed expectancy above 0.3 R per trade is unusually high; check the inputs")
    return PROP_SIM.result(
        value,
        parameters={
            "risk_grid": risk_grid,
            "n_paths": n_paths,
            "max_days": max_days,
            "model_kind": model.kind,
        },
        seed=seed,
        uncertainty=Uncertainty(
            kind="ci",
            level=0.95,
            low=best.p_pass_ci[0],
            high=best.p_pass_ci[1],
            note="Wilson interval of P(pass) at the best risk level",
        ),
        warnings=warnings,
    )


def sizing(
    equity: float,
    *,
    risk_fraction: float,
    stop_distance_pct: float,
    price: float,
    target_vol: float | None = None,
    asset_vol: float | None = None,
    returns: np.ndarray | None = None,
) -> Result[dict[str, Any]]:
    value: dict[str, Any] = {
        "fixed_fractional": metrics.fixed_fractional_size(equity, risk_fraction, stop_distance_pct, price)
    }
    if target_vol and asset_vol:
        value["vol_target"] = metrics.vol_target_size(equity, target_vol, asset_vol)
    if returns is not None and len(returns) >= 30:
        value["kelly"] = metrics.kelly(returns)
    return SIZING.result(
        value,
        parameters={
            "equity": equity,
            "risk_fraction": risk_fraction,
            "stop_distance_pct": stop_distance_pct,
            "price": price,
        },
    )


def recent_window_ms(days: int) -> tuple[int, int]:
    end = now_ms()
    return end - days * DAY_MS, end
