"""Bot Lab service: loads series, applies the engine, returns an epistemic Result."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from nexus.botlab import engine
from nexus.core.epistemics import MethodCard, Result, Status, register
from nexus.core.errors import ValidationFailed
from nexus.data.access import load_window

BOTLAB = register(
    MethodCard(
        id="botlab.backtest",
        name="Bot Lab backtest (bracket exits, prop-firm costs, out-of-sample verdict)",
        system="quant_laboratory",
        status=Status.SIMULATED,
        summary="Signals on closed bars enter at the next open; stop and target from ATR; stop assumed first when "
        "a bar touches both; commission per fill and hourly swap; best grid point chosen on the training period "
        "and judged on the later test period; Deflated Sharpe for the number of combinations; monthly evaluation "
        "starts on the test period under the chosen rules and risk guard.",
        assumptions=(
            "Fills at the next bar's open plus fixed slippage; stops can gap (fill at the open).",
            "Costs follow the selected preset (MyFundedPerps crypto: 0.03 % per fill, 0.03 % swap per day).",
        ),
        limitations=(
            "Bar data cannot show the order of moves inside a bar; the stop-first rule is conservative.",
            "A historical test is not a forecast; an edge that survived out of sample can still disappear.",
            "Evaluation runs update equity at exits; floating losses are bounded by the stops.",
        ),
        references=("Bailey & López de Prado (2014), The Deflated Sharpe Ratio",),
    )
)


def backtest(
    s: Session,
    series_ids: list[int],
    *,
    timeframe: str | None,
    strategy: str,
    grid: dict[str, list[float]] | None,
    exits: engine.Exits,
    costs: engine.Costs,
    train_frac: float,
    rules: dict[str, Any] | None,
    risk_pct: float,
    max_positions: int,
    reserve_frac: float,
    seed: int,
) -> Result[dict[str, Any]]:
    if not 1 <= len(series_ids) <= 12:
        raise ValidationFailed("choose 1–12 series")
    windows = [load_window(s, sid, resolution=timeframe, min_bars=200, max_bars=150_000) for sid in series_ids]
    if len({w.synthetic for w in windows}) > 1:
        raise ValidationFailed("cannot mix synthetic and real series in one analysis")
    data = {w.series.symbol: w.bars for w in windows}
    if len(data) != len(windows):
        raise ValidationFailed("choose each market once")
    value = engine.run(
        data,
        strategy,
        grid,
        exits,
        costs,
        train_frac=train_frac,
        rules=rules,
        risk_pct=risk_pct,
        max_positions=max_positions,
        reserve_frac=reserve_frac,
        seed=seed,
    )
    value["markets"] = [
        {
            "symbol": w.series.symbol,
            "series_id": w.series.id,
            "resolution": w.resolution,
            "bars": len(w.bars),
            "synthetic": w.synthetic,
        }
        for w in windows
    ]
    warnings = [x for w in windows for x in w.warnings()]
    if windows[0].synthetic:
        warnings.append("synthetic data: results describe the generator, not a real market")
    if value["verdict"]["code"] == "edge_survived" and value["combinations"] > 1:
        warnings.append(f"chosen from {value['combinations']} combinations: confirm on new data before trading it")
    return BOTLAB.result(
        value,
        parameters={
            "series_ids": series_ids,
            "timeframe": timeframe,
            "strategy": strategy,
            "grid": grid,
            "exits": exits.__dict__,
            "costs": costs.__dict__,
            "train_frac": train_frac,
            "risk_pct": risk_pct,
            "max_positions": max_positions,
            "reserve_frac": reserve_frac,
        },
        snapshots=[w.snapshot.sha256 for w in windows],
        warnings=warnings,
        seed=seed,
    )
