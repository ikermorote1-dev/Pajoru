"""Read-only connection to the official MyFundedPerps REST API (docs.myfundedperpetuals.com).

* The client can only send ``GET`` requests: Pajoru never places, modifies or closes orders here.
* The API key is used for the duration of one request and never stored or logged. A Read Only key
  is enough; ``fp_test_`` keys reach sandbox accounts, ``fp_live_`` keys reach challenge accounts.
* The account's rules (``requirements`` + ``trading-policy``) are mapped to :class:`RuleParams`, so the
  simulator and the compliance checks use the account's real rules instead of a template.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from nexus.core.errors import ProviderError, ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.risk.rules import RuleParams

SANDBOX_URL = "https://sandbox.myfundedperpetuals.com"
LIVE_URL = "https://developers.myfundedperpetuals.com"
CRYPTO_COMMISSION_PER_FILL = 0.0003  # official: 0.03 % of notional per fill
CRYPTO_SWAP_PER_DAY = 0.0003  # official: 0.03 % of notional per day, charged hourly
NY = "America/New_York"
POSITION_FIELDS = ("symbol", "side", "size", "entry_price", "leverage", "realized_pnl", "fees", "funding")


def environment_for(api_key: str) -> tuple[str, str]:
    key = api_key.strip()
    if key.startswith("fp_test_"):
        return "sandbox", SANDBOX_URL
    if key.startswith("fp_live_"):
        return "live", LIVE_URL
    raise ValidationFailed("a MyFundedPerps API key starts with fp_test_ (sandbox) or fp_live_ (live)")


class MfpClient:
    """GET-only client. ``http`` is injectable for tests."""

    def __init__(self, api_key: str, http: HttpClient | None = None) -> None:
        self.environment, self.base = environment_for(api_key)
        self._auth = {"Authorization": f"Bearer {api_key.strip()}", "Accept": "application/json"}
        self.http = http or HttpClient(timeout_s=20, retries=2)

    def _get(self, path: str) -> Any:
        resp = self.http.get(self.base + path, headers=self._auth)
        if resp.status_code in (401, 403):
            code = _error_code(resp)
            raise ProviderError(
                f"MyFundedPerps rejected the key ({resp.status_code} {code}); check that it is a valid "
                f"{'fp_test_' if self.environment == 'sandbox' else 'fp_live_'} key",
                details={"status": resp.status_code, "code": code},
            )
        if resp.status_code != 200:
            raise ProviderError(
                f"MyFundedPerps {path} returned HTTP {resp.status_code}", details={"code": _error_code(resp)}
            )
        return resp.json().get("data")

    def get_page(self, path: str) -> dict[str, Any]:
        """A paginated list: the whole body (data, has_more, next_cursor)."""
        resp = self.http.get(self.base + path, headers=self._auth)
        if resp.status_code != 200:
            raise ProviderError(
                f"MyFundedPerps {path.split('?', maxsplit=1)[0]} returned HTTP {resp.status_code}",
                details={"code": _error_code(resp)},
            )
        return dict(resp.json())

    def accounts(self) -> list[dict[str, Any]]:
        return list(self._get("/v1/accounts") or [])

    def account(self, account_id: str) -> dict[str, Any]:
        return dict(self._get(f"/v1/accounts/{quote(str(account_id), safe='')}"))

    def policy(self, account_id: str) -> dict[str, Any]:
        return dict(self._get(f"/v1/accounts/{quote(str(account_id), safe='')}/trading-policy"))

    def positions(self, account_id: str) -> list[dict[str, Any]]:
        return list(self._get(f"/v1/positions?account_id={quote(str(account_id), safe='')}") or [])

    def close(self) -> None:
        self.http.close()


def _error_code(resp: Any) -> str | None:
    try:
        return str(resp.json()["error"]["code"])
    except Exception:
        return None


def rules_to_params(account: dict[str, Any], policy: dict[str, Any]) -> RuleParams:
    """The account's own rules as RuleParams (percentages in the API are whole numbers: 4 = 4 %)."""
    req = account["risk"]["requirements"]
    rules = {r["id"]: r.get("parameters", {}) for r in policy.get("account_rules", [])}
    dd = rules.get("max-drawdown", {})
    consistency = req.get("consistency_pct") or rules.get("consistency", {}).get("pct") or 0
    return RuleParams(
        account_size=float(account["starting_balance"]),
        profit_target_pct=(req["profit_target_pct"] / 100) if req.get("profit_target_pct") else None,
        max_drawdown_pct=req["max_drawdown_pct"] / 100,
        drawdown_type="static" if dd.get("type", "static") == "static" else "trailing_intraday",
        daily_loss_pct=(req["daily_loss_pct"] / 100) if req.get("daily_loss_pct") else None,
        daily_reset_timezone=NY,
        daily_reset_hour=0,
        min_trading_days=int(req.get("minimum_trading_days") or 0),
        time_limit_days=None,
        consistency_max_day_share=(consistency / 100) if consistency else None,
        commission_rate_per_fill=0.0 if policy.get("fee_exempt") else CRYPTO_COMMISSION_PER_FILL,
        swap_rate_per_day=0.0 if policy.get("fee_exempt") else CRYPTO_SWAP_PER_DAY,
    )


def account_view(account: dict[str, Any], policy: dict[str, Any], positions: list[dict[str, Any]]) -> dict[str, Any]:
    """Everything the UI shows for one account, with limits in currency and the share already used."""
    risk = account["risk"]
    params = rules_to_params(account, policy)
    start = float(account["starting_balance"])
    daily_limit = params.daily_loss_pct * start if params.daily_loss_pct else None
    dd_limit = params.max_drawdown_pct * start
    room = risk.get("daily_loss_room")
    dd_room = risk.get("max_drawdown_room")
    limits = policy.get("limits", {})
    return {
        "id": account["id"],
        "account_number": account.get("account_number"),
        "name": account.get("display_name") or account.get("name"),
        "stage": account.get("stage"),
        "status": account.get("status"),
        "starting_balance": start,
        "balance": account.get("balance"),
        "equity": risk.get("equity"),
        "unrealized_pnl": risk.get("unrealized_pnl"),
        "marks_complete": risk.get("marks_complete"),
        "observed_at": risk.get("observed_at"),
        "daily_loss": {
            "limit": daily_limit,
            "floor": risk.get("daily_loss_floor"),
            "room": room,
            "used_share": (1 - room / daily_limit) if daily_limit and room is not None else None,
        },
        "max_drawdown": {
            "limit": dd_limit,
            "floor": risk.get("max_drawdown_floor"),
            "room": dd_room,
            "used_share": (1 - dd_room / dd_limit) if dd_room is not None else None,
        },
        "profit": {
            "target": params.profit_target_pct * start if params.profit_target_pct else None,
            "remaining": risk.get("remaining_profit_equity"),
        },
        "rules": params.model_dump(),
        "policy": {
            "manual_trading_blocked": policy.get("manual_trading_blocked"),
            "opening_exposure_restricted": policy.get("opening_exposure_restricted"),
            "payout_pending": policy.get("payout_pending"),
            "max_open_positions": limits.get("max_open_positions"),
            "trades_per_minute": limits.get("trades_per_minute"),
            "min_order_notional_usd": limits.get("min_order_notional_usd"),
        },
        "open_positions": [
            {
                k: p.get(k)
                for k in ("symbol", "side", "size", "entry_price", "leverage", "realized_pnl", "fees", "funding")
            }
            for p in positions
        ],
    }


def snapshot(api_key: str, http: HttpClient | None = None) -> dict[str, Any]:
    client = MfpClient(api_key, http)
    try:
        listed = client.accounts()
        accounts = [a for a in listed if a.get("status") == "active"] or listed
        views = []
        for a in accounts[:10]:
            full = client.account(a["id"])
            views.append(account_view(full, client.policy(a["id"]), client.positions(a["id"])))
        return {"environment": client.environment, "accounts": views}
    finally:
        client.close()
