"""Injected decision-provider boundary; Stage 1 never contacts a model service.

The real-provider settings describe the instructor's OpenAI Decisions API
integration. Selecting that provider remains fail-closed until a later,
explicitly authorized live-provider verification milestone.
"""
import math
import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Mapping, Optional, Protocol


class ProviderUnavailable(RuntimeError):
    """Safe, caller-visible provider failure with no credentials or raw reply."""


class ProviderTimeout(TimeoutError):
    """A provider did not finish within its configured deadline."""


class ProviderInvalidOutput(ProviderUnavailable):
    """A provider reply failed the strict categorical response contract."""


class RealProviderDisabled(ProviderUnavailable):
    """Network-backed model requests are prohibited for this milestone."""


class DecisionProvider(Protocol):
    name: str
    model: str

    async def decide(self, snapshot: Dict[str, Any]) -> Any:
        """Return an untrusted proposal for independent backend validation."""
        ...


@dataclass(frozen=True)
class RealProviderConfig:
    """Backend-only configuration, intentionally without an enabled flag.

    A future adapter would submit a named choice question and frozen snapshot
    to POST /v1/decisions. Stage 1 has no HTTP request implementation.
    """

    model: str = "gpt-6-luna"
    api_key: Optional[str] = field(default=None, repr=False)
    timeout_seconds: float = 5.0
    endpoint: str = "https://api.openai.com/v1/decisions"

    @classmethod
    def from_environment(cls, environment: Optional[Mapping[str, str]] = None):
        values = os.environ if environment is None else environment
        try:
            timeout = float(values.get("AI_DECISION_TIMEOUT_SECONDS", "5"))
        except (TypeError, ValueError):
            raise ValueError("AI_DECISION_TIMEOUT_SECONDS must be a number from 0.05 to 30") from None
        if not math.isfinite(timeout) or not 0.05 <= timeout <= 30:
            raise ValueError("AI_DECISION_TIMEOUT_SECONDS must be a number from 0.05 to 30")
        model = values.get("AI_DECISION_MODEL", "gpt-6-luna")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("AI_DECISION_MODEL must be a nonempty model name of at most 200 characters")
        return cls(model=model, api_key=values.get("OPENAI_API_KEY"), timeout_seconds=timeout)


class DisabledRealProvider:
    name = "openai"

    def __init__(self, config: RealProviderConfig):
        self.config = config
        self.model = config.model
        self.timeout_seconds = config.timeout_seconds

    async def decide(self, snapshot: Dict[str, Any]) -> Any:
        raise RealProviderDisabled("Live model requests are disabled for Stage 1")


class DeterministicMockProvider:
    """A reproducible strategy stub, visibly distinct from a live AI model."""

    name = "mock"
    model = "deterministic-v1"
    timeout_seconds = 5.0

    async def decide(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if snapshot["symbol"] != "AAPL":
                raise ValueError
            quantity = snapshot["order_quantity"]
            cash = snapshot["account"]["cash_micros"]
            shares = snapshot["account"]["shares"]
            raw_price = snapshot["candle"]["close"]
            if any(isinstance(value, bool) or not isinstance(value, int)
                   for value in (quantity, cash, shares)):
                raise ValueError
            if not 1 <= quantity <= 1_000_000 or cash < 0 or shares < 0 or isinstance(raw_price, bool):
                raise ValueError
            price = Decimal(str(raw_price))
            if not price.is_finite() or price <= 0:
                raise ValueError
            price_micros = int((price * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
            if price_micros <= 0:
                raise ValueError
            crossover = snapshot["sma"]["crossover"]
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise ProviderUnavailable("Mock provider requires a valid frozen snapshot") from None

        action = "HOLD"
        proposed_quantity = 0
        if crossover in ("up", "upward") and cash >= price_micros * quantity:
            action, proposed_quantity = "BUY", quantity
        elif crossover in ("down", "downward") and shares >= quantity:
            action, proposed_quantity = "SELL", quantity
        return {
            "action": action,
            "quantity": proposed_quantity,
            "explanation": "Deterministic offline mock proposal based on the frozen crossover and account limits.",
        }


def provider_from_environment(environment: Optional[Mapping[str, str]] = None, *, guard=None, client=None) -> DecisionProvider:
    values = os.environ if environment is None else environment
    selection = values.get("AI_DECISION_PROVIDER", "mock")
    if selection == "mock":
        return DeterministicMockProvider()
    if selection == "openai":
        config = RealProviderConfig.from_environment(values)
        if guard is None or not guard.enabled:
            return DisabledRealProvider(config)
        from backend.app.services.openai_decisions import OpenAIDecisionProvider
        return OpenAIDecisionProvider(config, guard=guard, client=client)
    raise ValueError("AI_DECISION_PROVIDER must be mock or openai; live requests remain disabled")
