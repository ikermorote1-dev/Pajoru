"""Does the risk policy still help when the edge is estimated from a handful of trades?

The risk policy is optimal for the edge it is given. A trader only knows an estimate, from the trades taken so
far. This study measures what that uncertainty costs:

1. pick a true edge (win rate, payoff) and draw ``n`` trades from it, as a trader's history;
2. from those trades alone, solve the risk policy and choose the best fixed risk (by simulation, with the
   same estimated edge), so both rules get exactly the same information;
3. score both rules under the *true* edge, with common random numbers.

Repeated over win rates, history lengths and random histories, it reports the average chance of passing of
each rule, the gain, and how often the policy did at least as well as the fixed risk. It also reports the
policy solved with the true edge (what perfect knowledge would give), so the cost of estimation is visible.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from nexus.risk import sizing
from nexus.risk.rules import RuleParams

STUDY_RULES = RuleParams(
    account_size=100_000,
    profit_target_pct=0.10,
    max_drawdown_pct=0.06,
    daily_loss_pct=0.03,
    commission_rate_per_fill=0.0003,
)
FEE_PER_RISK = 2 * 0.0003 / 0.01  # two fills on a 1 % stop
WIN_RATES = (0.40, 0.42, 0.45, 0.48)
PAYOFF = 1.8
HISTORIES = (30, 60, 120)
TRADES_PER_DAY = 3
DAYS = 30


def _best_fixed(sol: sizing.Solution, outcomes: sizing.Outcomes, *, n_paths: int, seed: int) -> int:
    common: dict[str, Any] = {
        "fee_per_risk": FEE_PER_RISK,
        "trades_per_day": TRADES_PER_DAY,
        "days": DAYS,
        "n_paths": n_paths,
    }
    scores = {
        a: sizing.simulate_policy(sol, STUDY_RULES, outcomes, seed=seed, fixed_action=a, **common)["p_pass"]
        for a in range(len(sol.actions))
        if sol.actions[a] > 0
    }
    return max(scores, key=lambda a: scores[a])


def run_study(*, reps: int = 12, n_paths: int = 4000, seed: int = 7) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    common: dict[str, Any] = {
        "fee_per_risk": FEE_PER_RISK,
        "trades_per_day": TRADES_PER_DAY,
        "days": DAYS,
        "n_paths": n_paths,
    }
    cells: list[dict[str, Any]] = []
    for p in WIN_RATES:
        true = sizing.binary_outcomes(p, PAYOFF)
        oracle_sol = sizing.solve(
            STUDY_RULES, true, fee_per_risk=FEE_PER_RISK, trades_per_day=TRADES_PER_DAY, days=DAYS, with_fixed=False
        )
        oracle = sizing.simulate_policy(oracle_sol, STUDY_RULES, true, seed=seed, **common)["p_pass"]
        oracle_fixed_a = _best_fixed(oracle_sol, true, n_paths=n_paths // 2, seed=seed)
        oracle_fixed = sizing.simulate_policy(
            oracle_sol, STUDY_RULES, true, seed=seed, fixed_action=oracle_fixed_a, **common
        )["p_pass"]
        for n in HISTORIES:
            pol: list[float] = []
            fix: list[float] = []
            est: list[float] = []
            for r in range(reps):
                wins = rng.random(n) < p
                history = [PAYOFF if w else -1.0 for w in wins]
                if 0 < sum(wins) < n:
                    estimated = sizing.outcomes_from_r(history)
                else:  # all wins or all losses: the estimate is degenerate; use it as a two-outcome edge
                    estimated = sizing.binary_outcomes(min(max(sum(wins) / n, 0.02), 0.98), PAYOFF)
                est.append(float(sum(wins) / n))
                sol = sizing.solve(
                    STUDY_RULES,
                    estimated,
                    fee_per_risk=FEE_PER_RISK,
                    trades_per_day=TRADES_PER_DAY,
                    days=DAYS,
                    with_fixed=False,
                )
                fixed_a = _best_fixed(sol, estimated, n_paths=n_paths // 4, seed=seed + r)
                score_seed = seed + 1000 + r
                pol.append(sizing.simulate_policy(sol, STUDY_RULES, true, seed=score_seed, **common)["p_pass"])
                fix.append(
                    sizing.simulate_policy(sol, STUDY_RULES, true, seed=score_seed, fixed_action=fixed_a, **common)[
                        "p_pass"
                    ]
                )
            gains = np.array(pol) - np.array(fix)
            cells.append(
                {
                    "win_rate": p,
                    "history_trades": n,
                    "policy": float(np.mean(pol)),
                    "best_fixed": float(np.mean(fix)),
                    "gain": float(gains.mean()),
                    "gain_se": float(gains.std(ddof=1) / math.sqrt(reps)),
                    "share_policy_at_least_fixed": float(np.mean(gains >= -0.01)),
                    "estimated_win_rate_sd": float(np.std(est, ddof=1)),
                    "oracle_policy": oracle,
                    "oracle_fixed": oracle_fixed,
                }
            )
    return {
        "question": "Does the risk policy beat a fixed risk when the edge is estimated from the trader's own trades?",
        "rules": {"target": 0.10, "drawdown": 0.06, "daily_loss": 0.03, "account": 100_000},
        "payoff": PAYOFF,
        "trades_per_day": TRADES_PER_DAY,
        "days": DAYS,
        "fee_per_risk": FEE_PER_RISK,
        "reps": reps,
        "n_paths": n_paths,
        "seed": seed,
        "cells": cells,
    }
