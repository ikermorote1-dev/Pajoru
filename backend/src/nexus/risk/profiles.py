"""Built-in rule profiles.

MyFundedPerps values come from the firm's **official documentation** (Challenges and Rules, Elite
Accounts, Commissions and Fees; retrieved 2026-11-28). Rules can change: for a real account, the
account's own rules read through the MyFundedPerps API (``nexus.risk.mfp_api``) are authoritative.
Pajoru is not affiliated with MyFundedPerps.
"""

from __future__ import annotations

from typing import Any

from nexus.risk.rules import RuleParams

MFP_DOCS = "https://docs.myfundedperpetuals.com"
MFP_SOURCE = {
    "firm": "MyFundedPerps",
    "retrieved_at": "2026-11-28",
    "sources": [
        f"{MFP_DOCS}/guides/challenges-and-rules.md (official): targets, daily loss and static drawdown",
        f"{MFP_DOCS}/guides/elite-accounts.md (official): Elite 3% DLL / No DLL",
        f"{MFP_DOCS}/guides/commissions-and-fees.md (official): crypto commission 0.03 % per fill",
    ],
    "notes": "All percentages use starting balance. Account rules read through the API override these values.",
}

MFP_RULE_NOTES = [
    "Daily loss is measured from start-of-day equity at midnight America/New_York, with an allowance of "
    "the stated percentage of starting balance (official).",
    "Loss rules and the profit target use equity including open P&L; a momentary touch counts (official).",
    "Crypto commission 0.03 % of notional per fill and swap 0.03 % of notional per day, charged hourly "
    "(official); the simulator charges the swap for the average holding time you enter.",
    "No minimum trading days, no time limit and no consistency rule in evaluation (official).",
]

# Old identifiers (built from third-party listings) still resolve to the official profiles.
LEGACY_PROFILE_IDS = {
    "mfp-select-reported": "mfp-select",
    "mfp-prime-reported": "mfp-prime",
    "mfp-signature-reported": "mfp-signature",
    "mfp-elite-no-dll-reported": "mfp-elite-no-dll",
}


def _mfp(pid: str, plan: str, target: float, dd: float, daily: float | None, note: str | None = None) -> dict[str, Any]:
    return {
        "id": pid,
        "name": f"MyFundedPerps {plan}",
        "firm": "MyFundedPerps",
        "verified": True,
        "params": RuleParams(
            account_size=50_000,
            profit_target_pct=target,
            max_drawdown_pct=dd,
            drawdown_type="static",
            daily_loss_pct=daily,
            daily_reset_timezone="America/New_York",
            daily_reset_hour=0,
            min_trading_days=0,
            time_limit_days=None,
            consistency_max_day_share=None,
            commission_rate_per_fill=0.0003,
            swap_rate_per_day=0.0003,
        ).model_dump(),
        "source": {**MFP_SOURCE, "rule_notes": MFP_RULE_NOTES + ([note] if note else [])},
    }


BUILTIN_PROFILES: tuple[dict[str, Any], ...] = (
    _mfp("mfp-select", "Select", 0.09, 0.03, 0.03),
    _mfp("mfp-prime", "Prime", 0.12, 0.05, 0.03, "Prime is no longer sold; existing accounts keep these rules."),
    _mfp("mfp-signature", "Signature", 0.10, 0.06, 0.03),
    _mfp("mfp-elite-3-dll", "Elite (3% DLL)", 0.10, 0.05, 0.03),
    _mfp("mfp-elite-no-dll", "Elite (No DLL)", 0.10, 0.05, None),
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
