"""Independent offline text/vision boundaries; no network implementation."""
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from backend.app.services.decision_provider import DeterministicMockProvider, ProviderUnavailable, RealProviderDisabled


TOPIC_TERMS = (
    ("decision", ("decision", "propos", "recommend")),
    ("pnl", ("p&l", "pnl", "profit", "loss", "performance", "equity")),
    ("trades", ("trade", "order", "fill", "bought", "sold", "cash", "position", "shares", "balance")),
    ("sma", ("sma", "crossover", "moving average", "signal")),
    ("observations", ("observation", "quote", "volume", "timestamp", "source", "price")),
    ("summary", ("summar", "snapshot", "chart", "context")),
)


def question_topic(question):
    normalized = question.lower().strip()
    if any(term in normalized for term in ("tomorrow", "predict", "forecast", "future price")):
        return "insufficient_evidence"
    if re.search(r"^(?:please\s+)?(?:buy|sell|execute|place|close|trade|open)\b", normalized):
        return "insufficient_evidence"
    for topic, terms in TOPIC_TERMS:
        if any(term in normalized for term in terms):
            return topic
    return "insufficient_evidence"


class MockTextProvider:
    name = "mock-text"
    model = "grounded-template-v1"
    timeout_seconds = 5.0

    async def answer(self, context, question):
        topic = question_topic(question)
        reference = context["topic_refs"].get(topic)
        if reference is None:
            topic = "insufficient_evidence"
        return {
            "answer_key": topic,
            "evidence_refs": [reference] if topic != "insufficient_evidence" else [],
            "interpretation": "Deterministic offline text mock selected a saved-evidence topic. This is not a live AI answer.",
        }


class MockVisionProvider:
    name = "mock-vision"
    model = "snapshot-comparison-v1"
    timeout_seconds = 5.0

    async def analyze(self, snapshot, image_data_url):
        # Pixels are passed at this boundary for tests/future providers. This mock
        # intentionally reads frozen Python facts and cannot assess visual quality.
        proposal = await DeterministicMockProvider().decide(snapshot)
        return {
            "action": proposal["action"],
            "crossover": snapshot["sma"]["crossover"] or "none",
            "evidence": "sufficient",
            "interpretation": "Deterministic offline vision mock mirrors the frozen Python signal. It does not perform visual recognition.",
        }


@dataclass(frozen=True)
class InteractionProviderConfig:
    kind: str
    model: str
    api_key: Optional[str] = field(default=None, repr=False)
    timeout_seconds: float = 5.0
    endpoint: str = "https://api.openai.com/v1/decisions"


class DisabledInteractionProvider:
    def __init__(self, config):
        self.config, self.model = config, config.model
        self.name, self.timeout_seconds = "openai-" + config.kind, config.timeout_seconds

    async def answer(self, context, question):
        raise RealProviderDisabled("Live text requests are disabled")

    async def analyze(self, snapshot, image_data_url):
        raise RealProviderDisabled("Live vision requests are disabled")


def interaction_provider(kind, environment=None, *, guard=None, client=None):
    if kind not in ("text", "vision"):
        raise ValueError("Interaction provider kind must be text or vision")
    env = os.environ if environment is None else environment
    prefix = "AI_" + kind.upper()
    selected = env.get(prefix + "_PROVIDER", "mock")
    if selected == "mock":
        return MockTextProvider() if kind == "text" else MockVisionProvider()
    if selected != "openai":
        raise ValueError(prefix + "_PROVIDER must be mock or openai; live requests remain disabled")
    from backend.app.services.decision_provider import RealProviderConfig
    settings = RealProviderConfig.from_environment({
        "AI_DECISION_MODEL": env.get(prefix + "_MODEL", "gpt-6-luna"),
        "AI_DECISION_TIMEOUT_SECONDS": env.get(prefix + "_TIMEOUT_SECONDS", "5"),
        "OPENAI_API_KEY": env.get(prefix + "_API_KEY", env.get("OPENAI_API_KEY")),
    })
    config = InteractionProviderConfig(kind, settings.model, settings.api_key, settings.timeout_seconds)
    if guard is None or not guard.enabled:
        return DisabledInteractionProvider(config)
    from backend.app.services.openai_decisions import OpenAITextProvider, OpenAIVisionProvider
    adapter = OpenAITextProvider if kind == "text" else OpenAIVisionProvider
    return adapter(config, guard=guard, client=client)
