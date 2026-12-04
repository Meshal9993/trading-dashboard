"""The offline reviewer checks facts independently; it never contacts a model."""
import asyncio
from copy import deepcopy

import pytest

from backend.app.services.decision_provider import ProviderUnavailable
from backend.app.services.review_provider import (
    DisabledReviewerProvider, MockReviewerProvider, reviewer_from_environment,
)


def context(action="BUY", quantity=4, *, cash=1_000_000_000, shares=0, crossover="up"):
    snapshot_id, decision_id = "ds_" + "a" * 64, "4fde4773-37fb-48d4-a7f3-4bdc0d8920bb"
    timestamp = "2026-11-09T15:04:00Z"
    metadata = [{"timestamp": timestamp, "interval_end": "2026-11-09T15:05:00Z",
                 "is_complete": True, "is_coverage_complete": True} for _ in range(3)]
    return {
        "snapshot": {"snapshot_id": snapshot_id, "symbol": "AAPL", "mode": "recorded_market_snapshot",
                     "created_at": "2026-11-09T15:05:10+00:00", "expires_at": "2026-11-09T15:08:10+00:00",
                     "as_of": "2026-11-09T15:05:10+00:00",
                     "candle": {"timestamp": timestamp, "close": 100}, "candle_metadata": metadata[-1],
                     "metadata": metadata, "observations": [{"arrival_sequence": 1}],
                     "sma": {"short_period": 2, "long_period": 3, "short": 101 if crossover == "up" else 99,
                             "long": 100, "crossover": crossover},
                     "account": {"cash_micros": cash, "shares": shares, "orders": []},
                     "account_state": {"cursor": 5}, "order_quantity": 4},
        "analyst": {"decision_id": decision_id, "snapshot_id": snapshot_id,
                    "action": action, "quantity": quantity, "status": "valid",
                    "evidence_reference": "/api/decision-snapshots/" + snapshot_id},
        "review_clock": "2026-11-09T15:05:11+00:00", "evidence": {"vision": None, "image_data_url": None},
    }


@pytest.mark.parametrize("data,reason", [
    (context(), "supported"),
    (context(cash=399_999_999), "insufficient_cash"),
    (context(action="SELL", shares=3, crossover="down"), "insufficient_position"),
    (context(action="SELL", shares=4, crossover="down"), "supported"),
    (context(action="HOLD", quantity=0), "supported"),
    (context(action="BUY", crossover="down"), "unsupported_signal"),
    (context(quantity=1), "unsafe_quantity"),
    (context(action="HOLD", quantity=1), "unsafe_quantity"),
])
def test_independent_mock_checks_signal_account_and_quantity_without_mutation(data, reason):
    original = deepcopy(data)
    provider = MockReviewerProvider()
    reply = asyncio.run(provider.review(data))
    assert reply == asyncio.run(provider.review(data))
    assert reply["reason_code"] == reason
    assert reply["verdict"] == ("APPROVE" if reason == "supported" else "REJECT")
    assert reply["decision_id"] == data["analyst"]["decision_id"]
    assert reply["snapshot_id"] == data["snapshot"]["snapshot_id"]
    assert data == original


@pytest.mark.parametrize("change", ["expired", "backward", "stale_candle", "account_changed", "replay_advanced"])
def test_reviewer_independently_checks_freshness_and_current_account(change):
    data = context()
    if change == "expired":
        data["review_clock"] = "2026-11-09T15:08:11+00:00"
    elif change == "backward":
        data["review_clock"] = "2026-11-09T15:05:09+00:00"
    elif change == "stale_candle":
        data["snapshot"]["expires_at"] = "2026-11-09T15:10:00+00:00"
        data["review_clock"] = "2026-11-09T15:08:01+00:00"
    elif change == "account_changed":
        data["current_account"] = {"cash_micros": 1, "shares": 0, "orders": []}
    else:
        data["snapshot"]["mode"] = "replay"
        data["current_account"] = {**data["snapshot"]["account"], "cursor": 6}
    assert asyncio.run(MockReviewerProvider().review(data))["reason_code"] == "stale_snapshot"


def test_live_market_cursor_can_advance_without_changing_frozen_account():
    data = context()
    data["current_account"] = {**data["snapshot"]["account"], "cursor": 100}
    assert asyncio.run(MockReviewerProvider().review(data))["verdict"] == "APPROVE"


def test_missing_current_account_fails_closed_when_supplied_as_review_context():
    data = context()
    data["current_account"] = None
    reply = asyncio.run(MockReviewerProvider().review(data))
    assert reply["verdict"] == "REJECT" and reply["reason_code"] == "stale_snapshot"


@pytest.mark.parametrize("change", ["forming", "partial", "missing_observations", "wrong_evidence", "bad_sma", "bad_price"])
def test_reviewer_rejects_missing_or_contradictory_support(change):
    data = context()
    if change == "forming":
        data["snapshot"]["candle_metadata"]["is_complete"] = False
    elif change == "partial":
        data["snapshot"]["metadata"][0]["is_coverage_complete"] = False
    elif change == "missing_observations":
        data["snapshot"]["observations"] = []
    elif change == "wrong_evidence":
        data["analyst"]["evidence_reference"] = "made-up"
    elif change == "bad_sma":
        data["snapshot"]["sma"]["long"] = float("nan")
    else:
        data["snapshot"]["candle"]["close"] = True
    assert asyncio.run(MockReviewerProvider().review(data))["reason_code"] == "insufficient_evidence"


def test_reviewer_checks_same_visual_evidence_and_named_answers():
    data = context()
    data["evidence"] = {"vision": {"snapshot_id": data["snapshot"]["snapshot_id"], "status": "valid",
                                  "answers": {"action": "BUY", "crossover": "up", "evidence": "sufficient"}},
                        "image_data_url": "data:image/png;base64,controlled-provider-input"}
    assert asyncio.run(MockReviewerProvider().review(data))["verdict"] == "APPROVE"
    data["evidence"]["vision"]["answers"]["crossover"] = "down"
    assert asyncio.run(MockReviewerProvider().review(data))["reason_code"] == "insufficient_evidence"


@pytest.mark.parametrize("change", [{"action": "CLOSE"}, {"quantity": True}, {"quantity": 1_000_001}])
def test_unidentifiable_or_unrepresentable_proposals_fail_closed(change):
    data = context()
    data["analyst"].update(change)
    with pytest.raises(ProviderUnavailable):
        asyncio.run(MockReviewerProvider().review(data))


def test_real_reviewer_is_disabled_even_with_a_key_and_does_not_use_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Stage 3 reviewer must not send HTTP requests")
    monkeypatch.setattr("httpx.AsyncClient.request", forbidden)
    monkeypatch.setattr("httpx.Client.request", forbidden)
    provider = reviewer_from_environment({"AI_REVIEWER_PROVIDER": "openai", "AI_REVIEWER_API_KEY": "offline-placeholder"})
    assert isinstance(provider, DisabledReviewerProvider)
    assert "offline-placeholder" not in repr(provider.config)
    with pytest.raises(ProviderUnavailable, match="disabled"):
        asyncio.run(provider.review(context()))


@pytest.mark.parametrize("value", ["bad", "nan", "inf", "0", "31"])
def test_reviewer_configuration_bounds_deadlines(value):
    with pytest.raises(ValueError):
        reviewer_from_environment({"AI_REVIEWER_PROVIDER": "openai", "AI_REVIEWER_TIMEOUT_SECONDS": value})


def test_mock_default_and_unknown_provider_selection():
    assert isinstance(reviewer_from_environment({}), MockReviewerProvider)
    with pytest.raises(ValueError):
        reviewer_from_environment({"AI_REVIEWER_PROVIDER": "other"})
