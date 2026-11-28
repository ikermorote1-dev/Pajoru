"""Provider-independent LLM layer for the AI Market Investigator (System 05, ADR-006).

* ``OfflineProvider`` — deterministic, no network, no cost. Produces structured output from a
  caller-supplied deterministic builder. It is the default and the last link of every chain.
* ``AnthropicProvider`` — Claude through the official ``anthropic`` SDK (optional extra), with
  JSON-schema structured output (``output_config.format``), explicit effort, server-side
  refusal fallbacks, timeouts and per-call token/cost accounting.
* ``ProviderChain`` — tries providers in order, validates the structured output, records every
  call (tokens, cost, latency, status) and falls back on errors, refusals, invalid JSON or an
  exhausted monthly budget.

LLMs only plan and word reports. Every number in a report is checked by the verifier against
the evidence ledger, so a better language model improves prose, not facts.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import func, select

from nexus.config import Settings
from nexus.db.engine import Database
from nexus.db.models import LLMCall

log = logging.getLogger(__name__)

# USD per million tokens (input, output, cache read). Source: Anthropic pricing as of 2026-11.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-fable-5-2": (8.00, 40.00, 0.20),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> float:
    price = PRICES.get(model)
    if price is None:
        return 0.0
    p_in, p_out, p_cache = price
    return (input_tokens * p_in + output_tokens * p_out + cache_read * p_cache + cache_write * p_in * 1.25) / 1e6


@dataclass
class LLMRequest:
    agent: str
    system: str
    prompt: str
    schema: dict[str, Any]
    deterministic: Callable[[], dict[str, Any]]  # offline builder for the same structure
    max_tokens: int = 16_000
    validate: Callable[[dict[str, Any]], None] | None = None


@dataclass
class LLMResponse:
    data: dict[str, Any]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    attempts: list[dict[str, Any]] = field(default_factory=list)


class ProviderFailure(Exception):
    """A provider call that produced no usable output. ``cost_usd`` is what the call was billed anyway."""

    def __init__(self, message: str, *, cost_usd: float = 0.0, model: str | None = None) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd
        self.model = model


class LLMProvider(Protocol):
    name: str
    model: str
    paid: bool

    def complete(self, req: LLMRequest) -> LLMResponse: ...


class OfflineProvider:
    name = "offline"
    model = "deterministic-template-v1"
    paid = False

    def complete(self, req: LLMRequest) -> LLMResponse:
        t0 = time.perf_counter()
        data = req.deterministic()
        return LLMResponse(
            data=data, provider=self.name, model=self.model, latency_ms=int((time.perf_counter() - t0) * 1000)
        )


class AnthropicProvider:
    """Claude via the official SDK. Requires ``pip install 'nexus-omega[llm]'`` and an API key."""

    name = "anthropic"
    paid = True

    def __init__(self, settings: Settings) -> None:
        try:
            import anthropic
        except ModuleNotFoundError as exc:  # optional dependency
            raise ProviderFailure("the 'anthropic' package is not installed (pip install 'nexus-omega[llm]')") from exc
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        self._anthropic = anthropic
        # With no explicit key the SDK resolves ANTHROPIC_API_KEY / auth profiles itself.
        self._client = (
            anthropic.Anthropic(api_key=key, timeout=settings.llm_timeout_s, max_retries=2)
            if key
            else anthropic.Anthropic(timeout=settings.llm_timeout_s, max_retries=2)
        )
        self.model = settings.anthropic_model
        self.effort = settings.llm_effort

    def complete(self, req: LLMRequest) -> LLMResponse:
        a = self._anthropic
        t0 = time.perf_counter()
        try:
            resp = self._client.beta.messages.create(
                model=self.model,
                max_tokens=req.max_tokens,
                system=req.system,
                messages=[{"role": "user", "content": req.prompt}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": req.schema}},
                # Server-side refusal fallback: on a policy decline the API re-runs the request on a
                # fallback model chosen by refusal category, inside the same call.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.RateLimitError as exc:
            raise ProviderFailure(f"rate limited: {exc}") from exc
        except a.APITimeoutError as exc:
            raise ProviderFailure("request timed out") from exc
        except a.APIStatusError as exc:
            raise ProviderFailure(f"API error {exc.status_code}: {exc.message}") from exc
        except a.APIConnectionError as exc:
            raise ProviderFailure(f"connection error: {exc}") from exc
        latency = int((time.perf_counter() - t0) * 1000)
        usage = resp.usage
        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
        out_tok = int(getattr(usage, "output_tokens", 0) or 0)
        cache_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        cache_write = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        served_model = str(getattr(resp, "model", self.model))
        # A server-side fallback can answer with a model missing from PRICES: price it as the configured model
        # rather than as free, so the monthly budget still counts it.
        priced_as = served_model if served_model in PRICES else self.model
        cost = cost_usd(priced_as, in_tok, out_tok, cache_read, cache_write)
        if resp.stop_reason == "refusal":
            raise ProviderFailure("model declined the request (refusal)", cost_usd=cost, model=served_model)
        if resp.stop_reason == "max_tokens":
            raise ProviderFailure("output truncated at max_tokens", cost_usd=cost, model=served_model)
        text = next((str(getattr(b, "text", "")) for b in resp.content if getattr(b, "type", None) == "text"), None)
        if text is None:
            raise ProviderFailure("no text block in response", cost_usd=cost, model=served_model)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderFailure("response is not valid JSON", cost_usd=cost, model=served_model) from exc
        return LLMResponse(
            data=data,
            provider=self.name,
            model=served_model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            latency_ms=latency,
        )


class ProviderChain:
    def __init__(self, providers: list[LLMProvider], db: Database | None, *, monthly_budget_usd: float) -> None:
        if not providers or providers[-1].name != "offline":
            providers = [*providers, OfflineProvider()]
        self.providers = providers
        self.db = db
        self.monthly_budget_usd = monthly_budget_usd

    @classmethod
    def from_settings(cls, settings: Settings, db: Database | None) -> ProviderChain:
        providers: list[LLMProvider] = []
        for name in settings.llm_providers:
            if name == "offline":
                providers.append(OfflineProvider())
            elif name == "anthropic":
                try:
                    providers.append(AnthropicProvider(settings))
                except ProviderFailure as exc:
                    log.warning("anthropic provider unavailable: %s", exc)
            else:
                log.warning("unknown LLM provider %r ignored", name)
        return cls(providers, db, monthly_budget_usd=settings.llm_monthly_budget_usd)

    def month_spend(self) -> float:
        if self.db is None:
            return 0.0
        start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with self.db.session() as s:
            total = s.scalar(
                select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0)).where(
                    LLMCall.created_at >= int(start.timestamp() * 1000)
                )
            )
        return float(total or 0.0)

    def _record(
        self,
        investigation_id: str | None,
        agent: str,
        provider: LLMProvider,
        status: str,
        *,
        resp: LLMResponse | None = None,
        error: str | None = None,
        latency_ms: int = 0,
        billed_usd: float = 0.0,
        billed_model: str | None = None,
    ) -> None:
        if self.db is None:
            return
        with self.db.session() as s:
            s.add(
                LLMCall(
                    investigation_id=investigation_id,
                    agent=agent,
                    provider=provider.name,
                    model=resp.model if resp else (billed_model or provider.model),
                    input_tokens=resp.input_tokens if resp else 0,
                    output_tokens=resp.output_tokens if resp else 0,
                    cost_usd=resp.cost_usd if resp else billed_usd,
                    latency_ms=resp.latency_ms if resp else latency_ms,
                    status=status,
                    error=(error or "")[:2000] or None,
                )
            )

    def complete(self, req: LLMRequest, *, investigation_id: str | None = None) -> LLMResponse:
        attempts: list[dict[str, Any]] = []
        for provider in self.providers:
            if provider.paid and self.month_spend() >= self.monthly_budget_usd:
                attempts.append({"provider": provider.name, "status": "skipped", "reason": "monthly budget reached"})
                continue
            t0 = time.perf_counter()
            resp_: LLMResponse | None = None
            try:
                resp_ = provider.complete(req)
                if req.validate is not None:
                    req.validate(resp_.data)
                resp = resp_
            except Exception as exc:  # any provider failure → next provider
                latency = int((time.perf_counter() - t0) * 1000)
                reason = f"{type(exc).__name__}: {exc}"
                attempts.append({"provider": provider.name, "status": "failed", "reason": reason})
                # the tokens of a failed call are billed too: count them against the monthly budget
                billed = resp_.cost_usd if resp_ is not None else float(getattr(exc, "cost_usd", 0.0) or 0.0)
                billed_model = resp_.model if resp_ is not None else getattr(exc, "model", None)
                self._record(
                    investigation_id,
                    req.agent,
                    provider,
                    "failed",
                    error=reason,
                    latency_ms=latency,
                    billed_usd=billed,
                    billed_model=billed_model,
                )
                if provider.name == "offline":
                    raise
                continue
            self._record(investigation_id, req.agent, provider, "ok", resp=resp)
            attempts.append({"provider": provider.name, "status": "ok", "model": resp.model})
            resp.attempts = attempts
            return resp
        raise ProviderFailure(f"all providers failed: {attempts}")
