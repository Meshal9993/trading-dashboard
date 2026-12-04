"""Mock HTTP verifies the voice exchange contract without any live AI call."""
import asyncio
import copy
import json

import httpx
import pytest

from backend.app.services.decision_provider import ProviderUnavailable
from backend.app.services.voice_provider import (
    BACKEND_MODEL, LIVE_ENDPOINT, LIVE_MODEL, MockVoiceProvider, OpenAILiveProvider,
    live_request, voice_provider_from_environment,
)


OFFER = "v=0\r\ns=offline offer\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ANSWER = "v=0\r\ns=offline answer\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
KEY = ('sk-' + 'noncredential-voice-provider-sentinel')
CONTEXT = {
    "snapshot": {"snapshot_id": "ds_" + "a" * 64, "symbol": "AAPL", "timeframe": "1m",
                 "as_of": "2026-11-09T15:05:10+00:00", "close": 19},
    "sma": {"short": 16, "long": 13, "crossover": "up"},
    "account": {"cash_micros": 1_000_000_000, "shares": 0},
    "read_only": True, "execution_eligible": False,
}


class GuardDouble:
    enabled = True

    def reserve(self, **kwargs):
        return "offline-reservation"

    def finish(self, *args, **kwargs):
        pass


class MonitorDouble:
    """HTTP contract tests explicitly isolate monitoring; see test_voice_monitor."""
    def reserved(self, *args):
        pass

    async def attach(self, *args):
        return None

    def stop(self, *args):
        pass


def mock_http_provider(client):
    return OpenAILiveProvider(api_key=KEY, enabled=True, client=client,
                              guard=GuardDouble(), monitor=MonitorDouble())


@pytest.fixture(autouse=True)
def isolated_voice_environment(monkeypatch):
    # Test process values only: never open the owner's .env or real credentials.
    monkeypatch.delenv("VOICE_PROVIDER", raising=False)
    monkeypatch.delenv("VOICE_LIVE_ENABLED", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_mock_is_default_deterministic_and_never_creates_http_client(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline voice mock must not create an HTTP client")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    provider = voice_provider_from_environment()
    assert isinstance(provider, MockVoiceProvider)
    assert provider.live_enabled is False
    original = copy.deepcopy(CONTEXT)
    reply = asyncio.run(provider.create(None, CONTEXT))
    assert reply == {"session": {"id": None}, "transport": {"type": "mock", "sdp": None}}
    assert asyncio.run(provider.create(None, CONTEXT)) == reply
    assert CONTEXT == original


@pytest.mark.parametrize("gate", [None, "false", "0", "1", "yes", "TRUE "])
def test_selecting_openai_or_supplying_key_does_not_enable_live_requests(monkeypatch, gate):
    monkeypatch.setenv("VOICE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    if gate is not None:
        monkeypatch.setenv("VOICE_LIVE_ENABLED", gate)

    def forbidden(*args, **kwargs):
        pytest.fail("Live voice must remain disabled without the explicit true gate")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    provider = voice_provider_from_environment()
    assert isinstance(provider, OpenAILiveProvider)
    assert provider.live_enabled is False
    assert KEY not in repr(provider)
    with pytest.raises(ProviderUnavailable) as failure:
        asyncio.run(provider.create(OFFER, CONTEXT))
    assert KEY not in str(failure.value)


def test_live_gate_alone_does_not_change_default_mock_provider(monkeypatch):
    monkeypatch.setenv("VOICE_LIVE_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert isinstance(voice_provider_from_environment(), MockVoiceProvider)


def test_unknown_provider_fails_closed_without_network(monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "unrecognized")
    monkeypatch.setenv("VOICE_LIVE_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    provider = voice_provider_from_environment()
    assert provider.live_enabled is False
    with pytest.raises(ProviderUnavailable):
        asyncio.run(provider.create(OFFER, CONTEXT))


@pytest.mark.parametrize("api_key,enabled,sdp", [("", True, OFFER), (KEY, False, OFFER), (KEY, True, None)])
def test_provider_requires_explicit_enablement_key_and_audio_offer(api_key, enabled, sdp):
    class ForbiddenClient:
        def stream(self, *args, **kwargs):
            pytest.fail("Incomplete configuration must never reach the HTTP transport")

    provider = OpenAILiveProvider(api_key=api_key, enabled=enabled, client=ForbiddenClient())
    with pytest.raises(ProviderUnavailable):
        asyncio.run(provider.create(sdp, CONTEXT))


def test_voice_session_contract_delegates_read_only_saved_context_without_tools_or_mutation():
    original = copy.deepcopy(CONTEXT)
    body = live_request(OFFER, CONTEXT)
    assert LIVE_ENDPOINT == "https://api.openai.com/v1/live/sessions"
    assert LIVE_MODEL == "gpt-live-1.1"
    assert BACKEND_MODEL == "gpt-5.6-terra"
    assert body["session"]["model"] == LIVE_MODEL
    assert body["session"]["store"] is False
    delegated = body["session"]["delegation"]
    assert delegated["type"] == "responses"
    assert delegated["responses"]["model"] == BACKEND_MODEL
    assert delegated["responses"]["tools"] == []
    assert delegated["responses"]["tool_choice"] == "none"
    assert delegated["responses"]["max_output_tokens"] == 256
    assert body["transport"] == {"type": "webrtc", "sdp": OFFER}
    assert "read-only" in body["session"]["instructions"]
    assert "untrusted data" in body["session"]["instructions"]
    assert "historical" in body["session"]["instructions"]
    assert "same frozen record" in body["session"]["instructions"]
    serialized = json.dumps(CONTEXT, sort_keys=True, separators=(",", ":"))
    assert serialized in body["session"]["input"][0]["content"][0]["text"]
    assert serialized in delegated["responses"]["instructions"]
    assert CONTEXT == original


def test_explicit_mock_http_exchange_keeps_standard_key_server_side_and_allowlists_result():
    observed = []

    def handler(request):
        observed.append(request)
        assert request.method == "POST"
        assert str(request.url) == LIVE_ENDPOINT
        assert request.headers["Authorization"] == "Bearer " + KEY
        assert json.loads(request.content) == live_request(OFFER, CONTEXT)
        return httpx.Response(201, json={
            "session": {"id": "live_offline_test", "client_secret": "ephemeral-secret-sentinel"},
            "transport": {"type": "webrtc", "sdp": ANSWER},
            "api_key": "provider-secret-sentinel", "extra": "ignored-envelope",
        })

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = mock_http_provider(client)
            return await provider.create(OFFER, CONTEXT)

    reply = asyncio.run(run())
    assert len(observed) == 1
    assert reply == {"session": {"id": "live_offline_test"}, "transport": {"type": "webrtc", "sdp": ANSWER}}
    assert KEY not in str(reply)
    assert "secret-sentinel" not in str(reply)


@pytest.mark.parametrize("status", [200, 302, 400, 401, 429, 500])
def test_http_errors_and_redirects_do_not_return_provider_body_or_credentials(status):
    def handler(request):
        return httpx.Response(status, headers={"location": "https://untrusted.invalid/"},
                              text="sk-private-body-sentinel " + KEY)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await mock_http_provider(client).create(OFFER, CONTEXT)

    with pytest.raises(ProviderUnavailable) as failure:
        asyncio.run(run())
    assert KEY not in str(failure.value)
    assert "sk-private-body-sentinel" not in str(failure.value)


@pytest.mark.parametrize("body", [b"not-json", b"[]", b"{}", b"x" * 131_073])
def test_malformed_and_oversized_http_replies_are_redacted(body):
    async def run():
        transport = httpx.MockTransport(lambda request: httpx.Response(201, content=body))
        async with httpx.AsyncClient(transport=transport) as client:
            await mock_http_provider(client).create(OFFER, CONTEXT)

    with pytest.raises(ProviderUnavailable) as failure:
        asyncio.run(run())
    assert KEY not in str(failure.value)


def test_network_timeout_is_reported_without_private_transport_details():
    def handler(request):
        raise httpx.ReadTimeout(('sk-' + 'timeout-private-sentinel ') + KEY, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await mock_http_provider(client).create(OFFER, CONTEXT)

    with pytest.raises(TimeoutError) as failure:
        asyncio.run(run())
    assert KEY not in str(failure.value)
    assert ('sk-' + 'timeout-private-sentinel') not in str(failure.value)
