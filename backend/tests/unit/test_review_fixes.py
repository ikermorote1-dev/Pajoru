"""Regression tests for the correctness review of 0.1–0.3 (each test names the defect it guards against)."""

from __future__ import annotations

import json
from typing import Any, ClassVar

import httpx
import numpy as np
import pytest

from nexus.botlab import engine
from nexus.core.errors import ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.investigator.llm import LLMRequest, ProviderChain, ProviderFailure
from nexus.risk import mfp_api, mfp_history
from nexus.risk.rules import RuleParams, evaluate

from ..conftest import FIXTURES

DAY = 86_400_000
H = 3_600_000


def _params(**kw: Any) -> RuleParams:
    base: dict[str, Any] = {
        "account_size": 100_000,
        "profit_target_pct": 0.08,
        "max_drawdown_pct": 0.06,
        "drawdown_type": "static",
        "daily_loss_pct": None,
        "daily_reset_timezone": "UTC",
        "daily_reset_hour": 0,
        "min_trading_days": 0,
    }
    return RuleParams(**{**base, **kw})


class TestEvaluationPass:
    def test_a_breach_after_the_target_does_not_undo_the_pass(self) -> None:
        ts = np.array([0, DAY, 2 * DAY], dtype=np.int64)
        ev = evaluate(_params(), ts, np.array([100_000.0, 109_000.0, 93_000.0]))
        assert ev.status == "passed" and ev.passed_at == DAY and ev.breaches == []

    def test_a_breach_before_the_target_still_fails(self) -> None:
        ts = np.array([0, DAY, 2 * DAY], dtype=np.int64)
        ev = evaluate(_params(), ts, np.array([100_000.0, 93_000.0, 109_000.0]))
        assert ev.status == "failed" and ev.passed_at is None

    def test_the_pass_waits_for_the_minimum_trading_days(self) -> None:
        ts = np.arange(5, dtype=np.int64) * DAY
        eq = np.array([100_000.0, 109_000.0, 109_500.0, 110_000.0, 110_000.0])
        ev = evaluate(_params(min_trading_days=3), ts, eq)
        assert ev.status == "passed" and ev.passed_at == 3 * DAY  # the third day with a change, not the first


class TestBotLabRuns:
    RULES: ClassVar[dict[str, float]] = {
        "account_size": 100_000,
        "profit_target_pct": 0.08,
        "max_drawdown_pct": 0.06,
        "daily_loss_pct": 0.04,
    }

    def test_trades_still_open_after_the_last_entry_are_settled(self) -> None:
        big = engine.Trade("M0", 1, 1 * H, 50 * H, 100, 140, 1, 40.0, 40.0, "target")
        out = engine.challenge_runs(
            [big], self.RULES, risk_pct=0.25, max_positions=8, reserve_frac=0.4, start_ms=0, end_ms=25 * DAY
        )
        assert out["pass"] == 1 and out["unresolved"] == 0  # +40 R × 0.25 % = +10 %, past the 8 % target

    def test_a_temporary_lack_of_room_is_not_reported_as_stalled(self) -> None:
        # four losers use the room of day one (risk 1 %); the next day the room is back and a winner trades
        losers = [engine.Trade("M0", 1, k * H, k * H + 30 * 60_000, 100, 99, 1, -1.0, -1.0, "stop") for k in range(4)]
        extra = engine.Trade("M1", 1, 6 * H, 7 * H, 100, 99, 1, -1.0, -1.0, "stop")  # refused: no room today
        later = engine.Trade("M0", 1, DAY + H, DAY + 2 * H, 100, 101, 1, 1.0, 1.0, "target")
        out = engine.challenge_runs(
            [*losers, extra, later],
            self.RULES,
            risk_pct=1.0,
            max_positions=8,
            reserve_frac=0.4,
            start_ms=0,
            end_ms=25 * DAY,
        )
        assert out["stalled"] == 0 and out["unresolved"] == 1


class TestGrids:
    def test_parameters_that_cannot_work_are_refused(self) -> None:
        with pytest.raises(ValidationFailed):
            engine.expand_grid("rsi_reversion", {"period": [0], "lower": [30], "upper": [70]})
        with pytest.raises(ValidationFailed):
            engine.expand_grid("ema_cross", {"fast": [0], "slow": [10]})

    def test_a_huge_grid_is_refused_before_it_is_built(self) -> None:
        with pytest.raises(ValidationFailed) as exc:
            engine.expand_grid("ema_cross", {"fast": list(range(1, 2000)), "slow": list(range(2, 2001))})
        assert exc.value.details["combinations"] == 1999 * 1999


def test_fill_cursors_are_url_encoded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor")
        seen.append(cursor)
        if cursor is None:
            return httpx.Response(200, json={"data": [{"id": "a"}], "has_more": True, "next_cursor": "abc+/="})
        return httpx.Response(200, json={"data": [{"id": "b"}], "has_more": False})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(mfp_api, "HttpClient", lambda **kw: HttpClient(transport=transport, retries=0))
    client = mfp_api.MfpClient("fp_test_k")
    fills = mfp_history.fetch_fills(client, "acc/1")
    assert [f["id"] for f in fills] == ["a", "b"] and seen == [None, "abc+/="]


def test_a_null_balance_falls_back_to_the_starting_balance() -> None:
    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())
    params = mfp_api.rules_to_params(fix["account"], fix["policy"])
    account = {**fix["account"], "balance": None}
    out = mfp_history.summarise_account(mfp_history.AccountData(account, params, [], [], "none"))
    assert out["other_charges"] == 0.0


class _Billed:
    name = "anthropic"
    model = "claude-opus-5-5"
    paid = True

    def complete(self, req: LLMRequest) -> Any:
        raise ProviderFailure("output truncated at max_tokens", cost_usd=0.42, model="claude-opus-5-5")


def test_failed_but_billed_calls_count_against_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[tuple[str, dict[str, Any]]] = []
    chain = ProviderChain([_Billed()], None, monthly_budget_usd=10.0)
    monkeypatch.setattr(chain, "month_spend", lambda: 0.0)
    monkeypatch.setattr(chain, "_record", lambda _i, _a, provider, status, **kw: recorded.append((status, kw)))
    req = LLMRequest(agent="test", system="s", prompt="p", schema={}, deterministic=lambda: {"ok": True})
    resp = chain.complete(req)
    assert resp.provider == "offline"  # the paid call failed, the offline builder answered
    failed = [kw for status, kw in recorded if status == "failed"]
    assert failed and failed[0]["billed_usd"] == pytest.approx(0.42) and failed[0]["billed_model"] == "claude-opus-5-5"
