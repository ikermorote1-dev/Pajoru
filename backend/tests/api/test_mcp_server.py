"""The MCP server in sdk/mcp, driven by an in-memory MCP client against this API."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .conftest import Ctx

mcp = pytest.importorskip("mcp")
SERVER = Path(__file__).resolve().parents[3] / "sdk" / "mcp" / "pajoru_mcp.py"


def load() -> Any:
    spec = importlib.util.spec_from_file_location("pajoru_mcp", SERVER)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def call(mod: Any, tool: str, args: dict[str, Any]) -> Any:
    async def go() -> Any:
        async with mcp.Client(mod.server) as client:
            res = await client.call_tool(tool, args)
            assert not res.is_error, res
            if res.structured_content is not None:
                sc = res.structured_content
                return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
            return json.loads(res.content[0].text)

    return asyncio.run(go())


def test_mcp_tools_check_orders_and_read_the_account(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import copilot

    from ..unit.test_copilot import FakeFeed

    monkeypatch.setattr(copilot, "HyperliquidFeed", lambda *a, **kw: FakeFeed({"BTC": 90_000.0, "ETH": 3_000.0}))
    monkeypatch.setenv("PAJORU_URL", "http://testserver")
    monkeypatch.delenv("MFP_API_KEY", raising=False)  # the demo account
    mod = load()
    mod.set_http(TestClient(api.client.app, headers=api.h()))

    async def names() -> set[str]:
        async with mcp.Client(mod.server) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert asyncio.run(names()) == {"account_today", "check_order", "find_market", "trade_replay"}

    markets = call(mod, "find_market", {"symbol": "BTC"})
    assert any(m["market_id"] == "binance|BTCUSDT" for m in markets)

    g = call(mod, "check_order", {"market_id": "binance|BTCUSDT", "side": "buy", "size": 0.05, "stop_pct": 2})
    assert g["decision"] == "BLOCK" and any(c["id"] == "edge" and c["status"] == "fail" for c in g["checks"])

    today = call(mod, "account_today", {})
    assert today["environment"] == "sandbox" and today["room_today"] > 0
    assert today["next_trade"]["advice"].startswith("stop")  # the recorded account loses after costs

    replay = call(mod, "trade_replay", {})
    assert replay["trades"] == 17 and replay["status"] == "hypothetical"
