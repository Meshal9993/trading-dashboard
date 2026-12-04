import pytest


@pytest.fixture(autouse=True)
def no_external_feed(monkeypatch):
    """No test may start the production Yahoo worker implicitly."""
    monkeypatch.setenv("YAHOO_FEED_ENABLED", "false")
    monkeypatch.setenv("YAHOO_STREAM_ENABLED", "false")
    monkeypatch.setenv("AI_DECISION_PROVIDER", "mock")
    monkeypatch.setenv("AI_TEXT_PROVIDER", "mock")
    monkeypatch.setenv("AI_VISION_PROVIDER", "mock")
    monkeypatch.setenv("AI_REVIEWER_PROVIDER", "mock")
    monkeypatch.setenv("VOICE_PROVIDER", "mock")
    monkeypatch.setenv("VOICE_LIVE_ENABLED", "false")
    monkeypatch.setenv("LIVE_VERIFICATION_ENABLED", "false")
    monkeypatch.delenv("LIVE_VERIFICATION_RUN_ID", raising=False)
