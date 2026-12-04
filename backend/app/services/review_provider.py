"""Independent reviewer boundary. Stage 3 has no network-backed model calls.

The offline reviewer implements its own checks rather than calling the analyst
or the authoritative Python decision validator. A provider verdict is still an
untrusted proposal; the review service must independently enforce its rules.
"""
import math
import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Mapping, Optional, Protocol

from backend.app.services.decision_provider import ProviderUnavailable, RealProviderConfig, RealProviderDisabled
from backend.app.services.minute_candles import parse_time

MAX_QUANTITY = 1_000_000
MAX_INTEGER = (1 << 63) - 1
MAX_AGE_SECONDS = 180


class ReviewerProvider(Protocol):
    name: str
    model: str
    timeout_seconds: float

    async def review(self, context: Dict[str, Any]) -> Any:
        """Review one saved analyst proposal against its identical evidence."""
        ...


@dataclass(frozen=True)
class ReviewerConfig:
    model: str = "gpt-6-luna"
    api_key: Optional[str] = field(default=None, repr=False)
    timeout_seconds: float = 5.0
    endpoint: str = "https://api.openai.com/v1/decisions"


class DisabledReviewerProvider:
    name = "openai-reviewer"

    def __init__(self, config: ReviewerConfig):
        self.config = config
        self.model = config.model
        self.timeout_seconds = config.timeout_seconds

    async def review(self, context: Dict[str, Any]) -> Any:
        raise RealProviderDisabled("Live reviewer requests are disabled")


def whole_number(value, minimum=0, maximum=MAX_INTEGER):
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum


class MockReviewerProvider:
    """A deterministic second-role rule check, not a live AI model."""

    name = "mock-reviewer"
    model = "independent-rules-v1"
    timeout_seconds = 5.0

    async def review(self, context: Dict[str, Any]) -> Dict[str, Any]:
        try:
            snapshot, analyst = context["snapshot"], context["analyst"]
            snapshot_id, decision_id = snapshot["snapshot_id"], analyst["decision_id"]
            action, quantity = analyst["action"], analyst["quantity"]
            if (not isinstance(snapshot_id, str) or not isinstance(decision_id, str)
                    or action not in ("BUY", "SELL", "HOLD")
                    or not whole_number(quantity, maximum=MAX_QUANTITY)):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ProviderUnavailable("Reviewer requires an identifiable saved BUY, SELL or HOLD proposal") from None

        def result(reason, explanation):
            return {"verdict": "APPROVE" if reason == "supported" else "REJECT",
                    "reason_code": reason, "explanation": explanation,
                    "snapshot_id": snapshot_id, "decision_id": decision_id,
                    "action": action, "quantity": quantity}

        try:
            if snapshot["symbol"] != "AAPL" or analyst.get("snapshot_id") != snapshot_id:
                return result("invalid_proposal", "The proposal does not identify the supported frozen AAPL context.")
            account = snapshot["account"]
            cash, shares, configured = account["cash_micros"], account["shares"], snapshot["order_quantity"]
            if (not whole_number(cash) or not whole_number(shares)
                    or not whole_number(configured, 1, MAX_QUANTITY)):
                return result("invalid_proposal", "The frozen account or configured quantity is invalid.")
            if ((action == "HOLD" and quantity != 0)
                    or (action in ("BUY", "SELL") and (quantity == 0 or quantity != configured))):
                return result("unsafe_quantity", "The proposed whole-share quantity contradicts the configured order size.")
            now = parse_time(context["review_clock"])
            created, expires, as_of = (parse_time(snapshot[key]) for key in ("created_at", "expires_at", "as_of"))
            state, candle, sma = snapshot["candle_metadata"], snapshot["candle"], snapshot["sma"]
            interval_end = parse_time(state["interval_end"])
            if now < created or now >= expires or expires <= created:
                return result("stale_snapshot", "The frozen snapshot has expired or its creation clock is inconsistent.")
            market_clock = as_of if snapshot["mode"] == "replay" else now
            if (interval_end > as_of or parse_time(candle["timestamp"]) >= interval_end
                    or (market_clock - interval_end).total_seconds() > MAX_AGE_SECONDS):
                return result("stale_snapshot", "The selected completed candle is not fresh at the relevant market clock.")
            if state.get("is_complete") is not True or state.get("is_coverage_complete") is not True:
                return result("insufficient_evidence", "The selected interval is forming or has incomplete coverage.")
            if (not isinstance(snapshot.get("observations"), list) or not snapshot["observations"]
                    or analyst.get("evidence_reference") != "/api/decision-snapshots/" + snapshot_id):
                return result("insufficient_evidence", "The analyst lacks the matching recorded observation evidence.")
            short, long = sma["short"], sma["long"]
            if (not whole_number(sma["short_period"], 1, 2000)
                    or not whole_number(sma["long_period"], 1, 2000)
                    or sma["short_period"] >= sma["long_period"]
                    or any(isinstance(value, bool) or not isinstance(value, (int, float))
                           or not math.isfinite(value) or value <= 0 for value in (short, long))
                    or sma["crossover"] not in ("up", "down", None)):
                return result("insufficient_evidence", "Both completed-candle SMA readings and their supported crossover are required.")
            metadata = snapshot.get("metadata", [])
            if (len(metadata) < sma["long_period"]
                    or any(item.get("is_complete") is not True or item.get("is_coverage_complete") is not True
                           for item in metadata[-sma["long_period"]:])):
                return result("insufficient_evidence", "The active SMA window is not supported by fully covered completed intervals.")
            current = context.get("current_account")
            if "current_account" in context and not isinstance(current, dict):
                return result("stale_snapshot", "The current simulated account is unavailable for independent review.")
            if current is not None:
                if any(current.get(key) != account.get(key) for key in ("cash_micros", "shares", "orders")):
                    return result("stale_snapshot", "The current simulated cash, position or orders differ from the frozen account.")
                if snapshot["mode"] == "replay" and current.get("cursor") != snapshot["account_state"]["cursor"]:
                    return result("stale_snapshot", "The paper replay advanced after this account context was frozen.")
            raw_price = candle["close"]
            if isinstance(raw_price, bool) or not isinstance(raw_price, (int, float)):
                return result("insufficient_evidence", "A valid recorded candle close is required.")
            price = Decimal(str(raw_price))
            if not price.is_finite() or price <= 0:
                return result("insufficient_evidence", "A valid recorded candle close is required.")
            price_micros = int((price * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
            if not 0 < price_micros <= MAX_INTEGER:
                return result("insufficient_evidence", "The reference price is outside the simulator's supported range.")
            if ((action == "BUY" and (sma["crossover"] != "up" or short <= long))
                    or (action == "SELL" and (sma["crossover"] != "down" or short >= long))):
                return result("unsupported_signal", "The proposed action is unsupported by the recorded SMA crossover direction.")
            if action == "BUY" and quantity * price_micros > cash:
                return result("insufficient_cash", "Frozen simulated cash cannot fund the proposed whole-share purchase.")
            if action == "SELL" and quantity > shares:
                return result("insufficient_position", "The simulated account does not hold the proposed sale quantity.")
            if ((action == "BUY" and shares + quantity > MAX_INTEGER)
                    or (action == "SELL" and cash + quantity * price_micros > MAX_INTEGER)):
                return result("unsafe_quantity", "The proposal would exceed the simulator's account limits.")
            evidence = context.get("evidence") or {}
            visual = evidence.get("vision")
            if visual is not None:
                answers = visual.get("answers") or {}
                if (visual.get("snapshot_id") != snapshot_id or visual.get("status") != "valid"
                        or answers.get("action") != action or answers.get("crossover") != (sma["crossover"] or "none")
                        or answers.get("evidence") != "sufficient"
                        or not isinstance(evidence.get("image_data_url"), str)
                        or not evidence["image_data_url"].startswith("data:image/png;base64,")):
                    return result("insufficient_evidence", "The frozen chart evidence does not support this exact proposal.")
            if analyst.get("status") != "valid":
                return result("invalid_proposal", "The analyst proposal did not pass its recorded Python validation.")
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
            return result("insufficient_evidence", "The frozen evidence is missing or malformed; a new complete context is required.")
        return result("supported", "Independent offline review supports the frozen action, quantity, crossover and simulated-account limits. This creates no order.")


def reviewer_from_environment(environment: Optional[Mapping[str, str]] = None, *, guard=None, client=None) -> ReviewerProvider:
    env = os.environ if environment is None else environment
    selected = env.get("AI_REVIEWER_PROVIDER", "mock")
    if selected == "mock":
        return MockReviewerProvider()
    if selected != "openai":
        raise ValueError("AI_REVIEWER_PROVIDER must be mock or openai; live requests remain disabled")
    config = RealProviderConfig.from_environment({
        "AI_DECISION_MODEL": env.get("AI_REVIEWER_MODEL", "gpt-6-luna"),
        "AI_DECISION_TIMEOUT_SECONDS": env.get("AI_REVIEWER_TIMEOUT_SECONDS", "5"),
        "OPENAI_API_KEY": env.get("AI_REVIEWER_API_KEY", env.get("OPENAI_API_KEY")),
    })
    settings = ReviewerConfig(config.model, config.api_key, config.timeout_seconds)
    if guard is None or not guard.enabled:
        return DisabledReviewerProvider(settings)
    from backend.app.services.openai_decisions import OpenAIReviewerProvider
    return OpenAIReviewerProvider(settings, guard=guard, client=client)
