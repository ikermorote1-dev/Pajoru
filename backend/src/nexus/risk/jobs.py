"""Background jobs for Risk Intelligence."""

from __future__ import annotations

from typing import Any

from nexus.core.timeutil import DAY_MS, now_ms
from nexus.db.models import TradingAccount
from nexus.jobs.queue import JobContext, job_handler
from nexus.risk import service
from nexus.risk.accounts import HyperliquidAccountClient


@job_handler("risk.sync_hyperliquid")
def sync_hyperliquid(ctx: JobContext) -> dict[str, Any]:
    account_id = ctx.params["account_id"]
    client = HyperliquidAccountClient(ctx.services.settings.hyperliquid_api_url)
    with ctx.services.db.session() as s:
        acc = s.get_one(TradingAccount, account_id)
        address = acc.address
        assert address is not None
    ctx.progress(0.1, "reading account state", force=True)
    state = client.state(address)
    ts, equity = client.equity_history(address, "allTime")
    ctx.progress(0.5, "reading fills", force=True)
    end = now_ms()
    fills = client.fills(address, end - int(ctx.params.get("days", 30)) * DAY_MS, end)
    with ctx.services.db.session() as s:
        acc = s.get_one(TradingAccount, account_id)
        new_fills = service.store_fills(s, acc, fills)
        new_points = service.store_equity(s, acc, ts, equity)
        acc.synced_at = now_ms()
        acc.meta = {
            **(acc.meta or {}),
            "last_state": {
                "account_value": state.account_value,
                "total_notional": state.total_notional,
                "margin_used": state.margin_used,
                "positions": [p.__dict__ for p in state.positions],
                "as_of": state.as_of,
            },
        }
    return {
        "new_fills": new_fills,
        "new_equity_points": new_points,
        "positions": len(state.positions),
        "account_value": state.account_value,
    }
