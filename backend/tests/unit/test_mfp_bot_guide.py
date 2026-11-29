"""The sandbox bot follows the guide's write rules: idempotent retries, reconciliation and bulk resumes."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

BOT = Path(__file__).resolve().parents[3] / "bots" / "mfp_bot.py"


@pytest.fixture
def bot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    monkeypatch.setenv("MFP_API_KEY", "fp_test_bot")
    monkeypatch.setenv("MFP_LOG", str(tmp_path / "log.jsonl"))
    spec = importlib.util.spec_from_file_location("mfp_bot_under_test", BOT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mfp_bot_under_test"] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    return mod


def scripted(bot: ModuleType, monkeypatch: pytest.MonkeyPatch, replies: list[Any]) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    def fake(url: str, *, method: str = "GET", body: Any = None, headers: Any = None) -> Any:
        sent.append({"url": url, "method": method, "headers": dict(headers or {}), "body": body})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(bot, "http_raw", fake)
    return sent


def test_write_retries_keep_one_idempotency_key(bot: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = scripted(
        bot,
        monkeypatch,
        [
            (429, {"error": {"code": "rate_limited"}}, {"Retry-After": "1"}),
            (503, {}, {"Retry-After": "1"}),
            (201, {"data": {"id": "o1", "status": "pending"}}, {}),
        ],
    )
    out = bot.place_order(bot.Api(bot.SANDBOX), {"client_order_id": "c-1", "size": 1})
    assert out["id"] == "o1" and len(sent) == 3
    keys = {s["headers"]["Idempotency-Key"] for s in sent}
    assert len(keys) == 1  # the same operation, never a second order


def test_lost_placement_is_recovered_by_client_order_id(bot: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error

    lost = urllib.error.URLError("connection reset")
    sent = scripted(
        bot,
        monkeypatch,
        [lost] * (bot.Api.RETRIES + 1)
        + [
            (200, {"data": [{"id": "o7", "status": "filled", "client_order_id": "c-7"}]}, {}),
        ],
    )
    out = bot.place_order(bot.Api(bot.SANDBOX), {"client_order_id": "c-7", "size": 1})
    assert out["id"] == "o7" and sent[-1]["method"] == "GET" and "client_order_id=c-7" in sent[-1]["url"]


def test_rule_rejection_is_not_retried(bot: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = scripted(bot, monkeypatch, [(422, {"error": {"code": "exposure_cap", "request_id": "r1"}}, {})])
    with pytest.raises(bot.ApiError) as err:
        bot.place_order(bot.Api(bot.SANDBOX), {"client_order_id": "c-2"})
    assert err.value.code == "exposure_cap" and err.value.request_id == "r1" and len(sent) == 1


def test_pending_order_is_read_until_it_settles(bot: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = scripted(
        bot,
        monkeypatch,
        [
            (200, {"data": {"id": "o1", "status": "pending"}}, {}),
            (200, {"data": {"id": "o1", "status": "filled", "fill_price": 10.5}}, {}),
        ],
    )
    out = bot.await_order(bot.Api(bot.SANDBOX), {"id": "o1", "status": "pending"})
    assert out["status"] == "filled" and all(s["method"] == "GET" for s in sent)


def test_bulk_close_is_repeated_with_the_same_key(bot: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = scripted(
        bot,
        monkeypatch,
        [
            (202, {"data": {"status": "in_progress"}}, {"Retry-After": "1"}),
            (409, {"error": {"code": "operation_in_progress"}}, {}),
            (200, {"data": {"status": "completed"}}, {}),
        ],
    )
    out = bot.bulk(bot.Api(bot.SANDBOX), "/v1/accounts/a1/close-all-positions")
    assert out["data"]["status"] == "completed" and len(sent) == 3
    assert len({s["headers"]["Idempotency-Key"] for s in sent}) == 1
