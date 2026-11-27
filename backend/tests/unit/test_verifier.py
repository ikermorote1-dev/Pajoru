"""Acceptance E-1: hallucination safeguards of the claim verifier."""

from __future__ import annotations

import pytest

from nexus.investigator.evidence import Ledger
from nexus.investigator.llm import (
    LLMRequest,
    LLMResponse,
    OfflineProvider,
    ProviderChain,
    ProviderFailure,
    cost_usd,
)
from nexus.investigator.verifier import verify_claim

ASSETS = {"SYN-BTC", "BTC"}
ALL = {"SYN-BTC", "BTC", "SYN-ETH", "ETH"}
RANGE = ("2022-01-01", "2022-06-30")


@pytest.fixture
def ledger() -> Ledger:
    L = Ledger()
    L.add(
        agent="volatility_researcher",
        tool="dna.volatility",
        params={},
        status="calculated",
        method_id="x",
        summary="vol",
        values={"symbol": "SYN-BTC", "vol_close_to_close_pct": 74.12, "returns": 4343},
    )
    L.add(
        agent="anomaly_investigator",
        tool="dna.anomalies",
        params={},
        status="calculated",
        method_id="y",
        summary="anomalies",
        values={"symbol": "SYN-BTC", "shock_1_date": "2022-03-14", "shock_1_return_pct": -9.81},
    )
    L.add(
        agent="historical_researcher",
        tool="events.near",
        params={},
        status="observed",
        method_id=None,
        summary="none",
        values={"matches": 0},
    )
    L.add(
        agent="historical_researcher",
        tool="events.near",
        params={},
        status="observed",
        method_id=None,
        summary="match",
        values={"matches": 1, "match_1_event": "FOMC", "match_1_event_date": "2022-03-16"},
    )
    return L


def check(text: str, ids: list[str], ledger: Ledger):  # type: ignore[no-untyped-def]
    return verify_claim({"text": text, "evidence_ids": ids}, ledger, assets=ASSETS, data_range=RANGE, all_symbols=ALL)


def test_supported_claim_passes(ledger: Ledger) -> None:
    c = check("SYN-BTC annualised volatility was 74.12% over 4343 returns.", ["E1"], ledger)
    assert c.verified, c.issues
    assert c.numbers_checked == 2


def test_rounding_and_fraction_equivalence(ledger: Ledger) -> None:
    assert check("Volatility was about 74.1%.", ["E1"], ledger).verified
    assert check("Volatility was 0.7412 in annual terms.", ["E1"], ledger).verified


def test_fabricated_number_is_rejected(ledger: Ledger) -> None:
    c = check("SYN-BTC volatility was 91.5%.", ["E1"], ledger)
    assert not c.verified and any("91.5" in i for i in c.issues)


def test_no_citation_is_rejected(ledger: Ledger) -> None:
    assert not check("Volatility was high.", [], ledger).verified
    assert not check("Volatility was high.", ["E99"], ledger).verified


def test_date_outside_evidence_and_range_is_rejected(ledger: Ledger) -> None:
    assert check("The largest shock was -9.81% on 2022-03-14.", ["E2"], ledger).verified
    c = check("The largest shock was -9.81% on 2023-08-01.", ["E2"], ledger)
    assert not c.verified and any("2023-08-01" in i for i in c.issues)


def test_unknown_asset_is_rejected(ledger: Ledger) -> None:
    c = check("SYN-ETH volatility was 74.12%.", ["E1"], ledger)
    assert not c.verified and any("SYN-ETH" in i for i in c.issues)


@pytest.mark.parametrize(
    "phrase", ["BTC will rise next week", "a price target of 74.12%", "traders should buy now", "this is a buy signal"]
)
def test_forward_looking_language_is_rejected(ledger: Ledger, phrase: str) -> None:
    assert not check(phrase, ["E1"], ledger).verified


def test_causal_claims_need_documented_events(ledger: Ledger) -> None:
    assert not check("The -9.81% shock was caused by panic selling.", ["E2"], ledger).verified
    assert not check("The -9.81% shock was caused by the FOMC.", ["E2", "E3"], ledger).verified  # no match
    assert check("The -9.81% shock was caused by the FOMC on 2022-03-16.", ["E2", "E4"], ledger).verified
    assert check(
        "No documented event explains it; the cause is unknown due to missing records.", ["E3"], ledger
    ).verified


class _Failing:
    name = "flaky"
    model = "flaky-1"
    paid = False

    def complete(self, req: LLMRequest) -> LLMResponse:
        raise ProviderFailure("simulated outage")


class _BadJson:
    name = "bad"
    model = "bad-1"
    paid = False

    def complete(self, req: LLMRequest) -> LLMResponse:
        return LLMResponse(data={"unexpected": True}, provider=self.name, model=self.model)


def _req() -> LLMRequest:
    def validate(d: dict) -> None:  # type: ignore[type-arg]
        if "claims" not in d:
            raise ValueError("missing claims")

    return LLMRequest(
        agent="report_generator",
        system="s",
        prompt="p",
        schema={},
        deterministic=lambda: {"claims": [{"text": "ok", "evidence_ids": ["E1"]}]},
        validate=validate,
    )


def test_chain_falls_back_to_offline() -> None:
    chain = ProviderChain([_Failing(), _BadJson(), OfflineProvider()], None, monthly_budget_usd=1.0)
    resp = chain.complete(_req())
    assert resp.provider == "offline"
    assert [a["status"] for a in resp.attempts] == ["failed", "failed", "ok"]


def test_chain_always_ends_with_offline() -> None:
    chain = ProviderChain([_Failing()], None, monthly_budget_usd=1.0)
    assert chain.providers[-1].name == "offline"
    assert chain.complete(_req()).provider == "offline"


def test_cost_accounting() -> None:
    assert cost_usd("claude-opus-5-5", 1_000_000, 0) == pytest.approx(4.0)
    assert cost_usd("claude-opus-5-5", 0, 1_000_000) == pytest.approx(20.0)
    assert cost_usd("unknown-model", 1000, 1000) == 0.0


class _FakeBlock:
    def __init__(self, text: str) -> None:
        self.type = "text"
        self.text = text


class _FakeUsage:
    input_tokens = 1200
    output_tokens = 300
    cache_read_input_tokens = 0
    cache_creation_input_tokens = 0


class _FakeResponse:
    def __init__(self, text: str, stop_reason: str = "end_turn") -> None:
        self.content = [_FakeBlock(text)]
        self.usage = _FakeUsage()
        self.stop_reason = stop_reason
        self.model = "claude-opus-5-5"


class _FakeMessages:
    def __init__(self, response: _FakeResponse) -> None:
        self.response = response
        self.kwargs: dict = {}  # type: ignore[type-arg]

    def create(self, **kwargs):  # type: ignore[no-untyped-def]
        self.kwargs = kwargs
        return self.response


def _anthropic_provider(response: _FakeResponse):  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    from nexus.config import Settings
    from nexus.investigator.llm import AnthropicProvider

    p = AnthropicProvider(Settings(env="test", anthropic_api_key="sk-test-not-real"))  # type: ignore[arg-type]
    fake = _FakeMessages(response)
    p._client = SimpleNamespace(beta=SimpleNamespace(messages=fake))  # type: ignore[assignment]
    return p, fake


def test_anthropic_provider_request_shape_and_accounting() -> None:
    p, fake = _anthropic_provider(_FakeResponse('{"intent": ["volatility"], "focus": "x"}'))
    req = LLMRequest(
        agent="research_coordinator", system="sys", prompt="q", schema={"type": "object"}, deterministic=lambda: {}
    )
    resp = p.complete(req)
    assert resp.data == {"intent": ["volatility"], "focus": "x"}
    assert fake.kwargs["model"] == "claude-opus-5-5"
    assert fake.kwargs["output_config"]["format"]["type"] == "json_schema"
    assert fake.kwargs["output_config"]["effort"] == "medium"
    assert fake.kwargs["fallbacks"] == "default"
    assert "temperature" not in fake.kwargs
    assert resp.cost_usd == pytest.approx((1200 * 4 + 300 * 20) / 1e6)


@pytest.mark.parametrize(("text", "stop"), [("{}", "refusal"), ("not json", "end_turn"), ("{}", "max_tokens")])
def test_anthropic_provider_failures_trigger_fallback(text: str, stop: str) -> None:
    p, _ = _anthropic_provider(_FakeResponse(text, stop))
    with pytest.raises(ProviderFailure):
        p.complete(LLMRequest(agent="a", system="s", prompt="p", schema={}, deterministic=lambda: {}))
