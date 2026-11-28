"""Built-in rule profiles.

MyFundedPerps (operated by Funding Perpetuals Holdings, Inc.)
values below come from **third-party listings and the firm's press release**, retrieved on
2026-11-27. Sources disagree on some figures. Every profile is therefore marked
``verified = False`` and lists its assumptions: confirm the current rules with the firm
before relying on any result. Pajoru is not affiliated with MyFundedPerps.
"""

from __future__ import annotations

from typing import Any

from nexus.risk.rules import RuleParams

MFP_SOURCE = {
    "firm": "MyFundedPerps (Funding Perpetuals Holdings, Inc.)",
    "retrieved_at": "2026-11-27",
    "sources": [
        "MyFundedPerps press release on multi-asset perpetual futures (October 2026): one-step evaluation, "
        "static drawdown, 0.005 % per-fill commission",
        "propfirmmatch.com listing (plan comparison)",
        "damnpropfirms.com plan reviews (Select / Prime / Signature)",
    ],
    "notes": "Third-party figures disagree in places (e.g. Select $50K target listed as $4,500 = 9 %). "
    "Values here follow the plan comparison table. Not verified with the firm.",
}

MFP_ASSUMPTIONS = [
    "Daily loss limit measured from the start-of-day balance (not documented in the sources used).",
    "Trading day resets at 00:00 UTC (not documented in the sources used).",
    "Commission 0.005 % of notional per fill, i.e. 0.01 % per round trip.",
    "No consistency rule, no minimum trading days and no time limit, as listed by third parties.",
]


def _mfp(plan: str, target: float, dd: float, daily: float | None, sizes: list[int]) -> dict[str, Any]:
    return {
        "id": f"mfp-{plan.lower().replace(' ', '-')}-reported",
        "name": f"MyFundedPerps {plan} (reported)",
        "firm": "MyFundedPerps",
        "verified": False,
        "params": RuleParams(
            account_size=50_000,
            profit_target_pct=target,
            max_drawdown_pct=dd,
            drawdown_type="static",
            daily_loss_pct=daily,
            daily_reset_timezone="UTC",
            daily_reset_hour=0,
            min_trading_days=0,
            time_limit_days=None,
            consistency_max_day_share=None,
            commission_rate_per_fill=0.00005,
        ).model_dump(),
        "source": {**MFP_SOURCE, "account_sizes_usd": sizes, "assumptions": MFP_ASSUMPTIONS},
    }


BUILTIN_PROFILES: tuple[dict[str, Any], ...] = (
    _mfp("Select", 0.09, 0.03, 0.03, [10_000, 25_000, 50_000, 100_000]),
    _mfp("Prime", 0.12, 0.05, 0.03, [10_000, 25_000, 50_000, 100_000]),
    _mfp("Signature", 0.10, 0.06, 0.03, [10_000, 25_000, 50_000, 100_000]),
    _mfp("Elite No DLL", 0.10, 0.05, None, [5_000, 10_000, 25_000, 50_000]),
    {
        "id": "generic-trailing-eod",
        "name": "Generic evaluation — trailing end-of-day drawdown",
        "firm": None,
        "verified": True,
        "params": RuleParams(
            account_size=50_000,
            profit_target_pct=0.06,
            max_drawdown_pct=0.04,
            drawdown_type="trailing_eod",
            daily_loss_pct=0.02,
            min_trading_days=5,
        ).model_dump(),
        "source": {"notes": "Illustrative template defined by Pajoru, not any firm's rules."},
    },
)
