"""Pajoru as an MCP server: a pre-trade risk gate any AI agent can call before it trades.

Tools
  account_today   room left today, breach chance before the reset, next-trade risk, chance of passing
  check_order     GO, RESIZE or BLOCK for an order, with every check and its numbers
  find_market     the MyFundedPerps market id for a symbol
  trade_replay    your past trades at the size Pajoru would have advised, against what happened

Run it
  pip install "mcp>=1.20" httpx
  PAJORU_URL=https://pajoru.onrender.com MFP_API_KEY=fp_test_... python pajoru_mcp.py

Claude Desktop / Claude Code (mcpServers):
  {"pajoru": {"command": "python", "args": ["/path/to/pajoru_mcp.py"],
              "env": {"PAJORU_URL": "https://pajoru.onrender.com", "MFP_API_KEY": "fp_test_..."}}}

Without MFP_API_KEY it uses Pajoru's demo: a real sandbox account recorded on 29 November 2026.
The key goes only to the Pajoru server you name, once; Pajoru holds it and answers with a token. Pajoru
reads the account with GET requests only and never places an order: this server cannot trade.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]

INSTRUCTIONS = (
    "Pajoru checks orders for MyFundedPerps evaluation accounts. Before placing any order, call check_order. "
    "On BLOCK do not place it and tell the user why; on RESIZE use suggested_size; on GO it is within the "
    "user's limits and the risk policy. Every figure is simulated from the account and labelled; none is a "
    "forecast of the trade. Pajoru never places orders."
)

server = _Server(name="pajoru", instructions=INSTRUCTIONS)


class _Conn:
    """The HTTP client and the connection token, shared by every tool call."""

    http: httpx.Client | None = None
    token: str | None = None


conn = _Conn()


def base() -> str:
    return os.environ.get("PAJORU_URL", "https://pajoru.onrender.com").rstrip("/") + "/api/v1"


def set_http(client: httpx.Client | None) -> None:
    """Use this HTTP client (tests pass an in-process one) and forget the connection."""
    conn.http, conn.token = client, None


def _client() -> httpx.Client:
    if conn.http is None:
        # the free public instance can take a minute to wake up
        conn.http = httpx.Client(timeout=httpx.Timeout(120.0, connect=30.0), headers={"user-agent": "pajoru-mcp"})
    return conn.http


def _post(path: str, body: dict[str, Any], *, retry: bool = True) -> dict[str, Any]:
    if conn.token is None:
        r = _client().post(f"{base()}/risk/mfp/connect", json={"api_key": os.environ.get("MFP_API_KEY") or "demo"})
        _raise(r)
        conn.token = r.json()["connection"]
    r = _client().post(f"{base()}{path}", json={"api_key": conn.token, **body})
    if r.status_code == 401 and retry:  # the token expired: connect again once
        conn.token = None
        return _post(path, body, retry=False)
    _raise(r)
    out: dict[str, Any] = r.json()
    return out


def _raise(r: httpx.Response) -> None:
    if r.status_code >= 400:
        try:
            err = r.json().get("error") or {}
            msg = err.get("message") or r.text
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Pajoru {r.status_code}: {msg}")


@server.tool()
def account_today() -> dict[str, Any]:
    """Where the account stands today: room left before the binding floor, the simulated chance of touching
    it before the daily reset, the risk the policy advises for the next trade and the chance of passing."""
    view = _post("/risk/mfp/copilot", {})
    pol = _post("/risk/policy", {"mfp": {"api_key": conn.token}, "days": 30, "trades_per_day": 3, "n_paths": 4000})
    v = pol["value"]
    now, acc = v.get("now") or {}, v.get("account") or {}
    edge = v.get("expectancy_after_costs_r")
    losing = edge is not None and edge <= 0
    return {
        "account": view["account"].get("number"),
        "environment": view.get("environment"),
        "demo_recorded_at": view.get("demo_recorded_at"),
        "equity": view["account"]["equity"],
        "room_today": view["account"]["room"],
        "binding_floor": view["account"]["binding"],
        "minutes_to_reset": view["account"]["minutes_to_reset"],
        "breach_chance_before_reset": view["breach"]["p"],
        "edge_after_costs_r": edge,
        "edge_from": {"own_trades": acc.get("trades"), "assumed_trades": acc.get("assumed_trades", 0)},
        "next_trade": (
            {"advice": "stop: the trades so far lose money after costs", "risk_usd": 0}
            if losing
            else {"advice": "risk", "risk_fraction": now.get("risk"), "risk_usd": now.get("risk_usd")}
        ),
        "chance_of_passing": None if losing else now.get("p_pass_mc"),
        "status": "simulated",
    }


@server.tool()
def check_order(
    market_id: str,
    side: str,
    size: float,
    stop: float | None = None,
    stop_pct: float | None = None,
    breach_limit: float = 0.05,
    mode: str = "full",
) -> dict[str, Any]:
    """Check an order before placing it. side is buy or sell; give a stop price or stop_pct (distance in % of
    price). breach_limit is the largest chance of touching today's floor you accept. mode "limits" checks the
    stop, today's room and the breach chance only. Returns decision GO, RESIZE or BLOCK, suggested_size and
    every check with its numbers."""
    order: dict[str, Any] = {"market_id": market_id, "side": side, "size": size}
    if stop is not None:
        order["stop"] = stop
    if stop_pct is not None:
        order["stop_pct"] = stop_pct
    out = _post("/risk/gate", {"order": order, "breach_limit": breach_limit, "mode": mode})
    g = out["gate"]
    return {
        "decision": g["decision"],
        "suggested_size": g["suggested_size"],
        "headline": g["headline"],
        "checks": g["checks"],
        "order": out["order"],
        "breach": out["breach"],
        "status": "simulated",
    }


@server.tool()
def find_market(symbol: str) -> list[dict[str, Any]]:
    """MyFundedPerps market ids whose symbol matches, e.g. BTC -> binance|BTCUSDT."""
    view = _post("/risk/mfp/copilot", {})
    s = symbol.strip().upper()
    hits = [m for m in view.get("markets", []) if s in str(m.get("symbol", "")).upper() or s in m["market_id"].upper()]
    return hits[:20]


@server.tool()
def trade_replay() -> dict[str, Any]:
    """The account's closed trades replayed at the size the policy would have advised before each one, knowing
    only the trades closed by then, against what actually happened. Hypothetical: it did not happen."""
    v = _post("/risk/policy/replay", {})["value"]
    return {
        "actual": v["actual"],
        "at_pajoru_size": v["policy"],
        "difference_usd": v["difference_usd"],
        "trades": len(v["trades"]),
        "stopped_on": sum(1 for t in v["trades"] if t["policy_reason"] == "stop: losing edge"),
        "status": "hypothetical",
    }


if __name__ == "__main__":
    server.run()
