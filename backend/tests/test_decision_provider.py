"""Offline checks of the injected provider and fail-closed configuration."""
import asyncio
from copy import deepcopy

import pytest

from backend.app.services.decision_provider import (
    DeterministicMockProvider,
    DisabledRealProvider,
    ProviderUnavailable,
    RealProviderConfig,
    RealProviderDisabled,
    provider_from_environment,
)


def snapshot(crossover="up", cash=1_000_000_000, shares=0, quantity=4):
    return {"snapshot_id": "frozen-example", "symbol": "AAPL", "candle": {"close": 100},
            "sma": {"short": 101, "long": 100, "crossover": crossover},
            "account": {"cash_micros": cash, "shares": shares}, "order_quantity": quantity}


@pytest.mark.parametrize("data, action, quantity", [
    (snapshot(), "BUY", 4),
    (snapshot("up", cash=399_999_999), "HOLD", 0),
    (snapshot("down", shares=4), "SELL", 4),
    (snapshot("down", shares=3), "HOLD", 0),
    (snapshot(None), "HOLD", 0),
])
def test_mock_is_deterministic_and_leaves_context_unchanged(data, action, quantity):
    original = deepcopy(data)
    provider = DeterministicMockProvider()
    first = asyncio.run(provider.decide(data))
    assert first == asyncio.run(provider.decide(data))
    assert first["action"] == action
    assert first["quantity"] == quantity
    assert data == original


@pytest.mark.parametrize("invalid", [
    {"symbol": "MSFT"}, {"order_quantity": True}, {"order_quantity": 0},
    {"candle": {"close": float("nan")}}, {"account": {"cash_micros": 0, "shares": -1}},
])
def test_mock_rejects_invalid_context(invalid):
    data = snapshot()
    data.update(invalid)
    with pytest.raises(ProviderUnavailable):
        asyncio.run(DeterministicMockProvider().decide(data))


def test_real_adapter_is_disabled_even_when_a_key_is_configured(monkeypatch):
    def forbid_network(*args, **kwargs):
        pytest.fail("Stage 1 must not contact an external model provider")

    monkeypatch.setattr("httpx.AsyncClient.request", forbid_network)
    monkeypatch.setattr("httpx.Client.request", forbid_network)
    provider = provider_from_environment({"AI_DECISION_PROVIDER": "openai", "OPENAI_API_KEY": "test-secret"})
    assert isinstance(provider, DisabledRealProvider)
    assert provider.model == "gpt-6-luna"
    assert "test-secret" not in repr(provider.config)
    with pytest.raises(RealProviderDisabled, match="disabled"):
        asyncio.run(provider.decide(snapshot()))


@pytest.mark.parametrize("value", ["bad", "nan", "inf", "0", "31"])
def test_configuration_rejects_unbounded_deadline(value):
    with pytest.raises(ValueError, match="TIMEOUT"):
        RealProviderConfig.from_environment({"AI_DECISION_TIMEOUT_SECONDS": value})


def test_default_provider_is_mock_and_unknown_provider_is_rejected():
    assert isinstance(provider_from_environment({}), DeterministicMockProvider)
    with pytest.raises(ValueError, match="must be mock or openai"):
        provider_from_environment({"AI_DECISION_PROVIDER": "unknown"})
