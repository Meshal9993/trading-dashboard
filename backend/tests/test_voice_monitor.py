"""Offline HTTP/WebSocket doubles exercise remote voice cleanup, never live audio."""
import asyncio
import json
import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from backend.app.db.database import Database
from backend.app.db.voice import VoiceRepository
from backend.app.services.decision_provider import ProviderUnavailable
from backend.app.services.voice_monitor import VoiceMonitor, safe_usage
from backend.app.services.voice_provider import OpenAILiveProvider, live_request, voice_provider_from_environment
from backend.tests.test_voice_provider import ANSWER, CONTEXT, KEY, OFFER

NOW = datetime(2000, 1, 1, tzinfo=timezone.utc)  # Wall time must never drive the watchdog.


class Guard:
    enabled = True

    def __init__(self):
        self.requests, self.finishes, self.active = [], [], False

    def reserve(self, **request):
        if self.active or self.requests:
            raise ValueError("Verification is already reserved")
        self.requests.append(request)
        self.active = True
        return "offline-reservation"

    def finish(self, reservation, status, **details):
        self.finishes.append((status, details))
        if status == "closed" and details.get("server_confirmed") is True:
            self.active = False


class Socket:
    def __init__(self, *, acknowledge=True, failure=None):
        self.incoming = asyncio.Queue()
        self.sent, self.acknowledge, self.failure = [], acknowledge, failure
        self.exited = False

    async def __aenter__(self):
        if self.failure:
            raise self.failure
        return self

    async def __aexit__(self, *args):
        self.exited = True

    async def recv(self):
        value = await self.incoming.get()
        if isinstance(value, Exception):
            raise value
        return value

    async def send(self, raw):
        event = json.loads(raw)
        self.sent.append(event)
        if event == {"type": "session.close"} and self.acknowledge and not self.exited:
            await self.incoming.put(json.dumps({"type": "session.closed", "usage": {
                "seconds": 1.25, "active_seconds": 1, "paused_seconds": .25,
                "transcript": "secret-transcript-never-store"}}))

    async def event(self, event):
        await self.incoming.put(json.dumps(event))


class Connector:
    def __init__(self, socket):
        self.socket, self.calls = socket, []

    def __call__(self, endpoint, **kwargs):
        self.calls.append((endpoint, kwargs))
        return self.socket


def repository(tmp_path):
    database = Database(tmp_path / "offline-voice.sqlite3")
    database.initialize()
    return VoiceRepository(database)


def response(request):
    return httpx.Response(201, json={"session": {"id": "remote/opaque-id"},
                                    "transport": {"type": "webrtc", "sdp": ANSWER}})


def provider(repo, client, guard, connector, *, max_seconds=60, close_timeout=.05):
    monitor = VoiceMonitor(repo, lambda: NOW, KEY, guard, connect=connector,
                           max_seconds=max_seconds, close_timeout=close_timeout)
    return OpenAILiveProvider(KEY, enabled=True, client=client, guard=guard, monitor=monitor)


def records(repo):
    with repo.database.connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM voice_monitor_events ORDER BY id")]


def test_old_voice_flags_and_key_cannot_bypass_absent_shared_guard(monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "openai")
    monkeypatch.setenv("VOICE_LIVE_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.delenv("LIVE_VERIFICATION_ENABLED", raising=False)
    value = voice_provider_from_environment()
    assert value.live_enabled is False
    with pytest.raises(ProviderUnavailable):
        asyncio.run(value.create(OFFER, CONTEXT))


def test_attach_precedes_answer_and_stop_saves_only_confirmed_duration_usage(tmp_path, caplog):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket = Socket()
        connector = Connector(socket)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, connector)
            answer = await value.create_for_session("local-1", OFFER, CONTEXT)
            assert answer["transport"]["sdp"] == ANSWER
            assert len(connector.calls) == 1
            assert connector.calls[0][0].endswith("/remote%2Fopaque-id/attach")
            assert connector.calls[0][1]["additional_headers"] == {"Authorization": "Bearer " + KEY}
            assert guard.active is True
            assert socket.sent == []  # No WebRTC session.start.
            await socket.event({"type": "audio.delta", "delta": "audio-bytes-never-store"})
            await socket.event({"type": "transcript.delta", "delta": "text-never-store"})
            value.stop("local-1")
            await value.shutdown()
            assert socket.sent == [{"type": "session.close"}]
            assert guard.active is False
            assert socket.exited is True

    asyncio.run(run())
    saved = records(repo)
    assert saved[-1]["status"] == "closed"
    assert json.loads(saved[-1]["metadata_json"]) == {
        "usage": {"seconds": 1.25, "active_seconds": 1, "paused_seconds": .25}, "cost_known": False}
    assert repo.unfinished_monitors() == []
    persisted = repo.database.path.read_bytes()
    for secret in (KEY, OFFER, ANSWER, "audio-bytes-never-store", "text-never-store", "secret-transcript-never-store"):
        assert secret.encode() not in persisted
        assert secret not in caplog.text


def test_watchdog_uses_monotonic_time_with_a_frozen_historical_app_clock(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket, loop = Socket(), asyncio.get_running_loop()
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, Connector(socket), max_seconds=.03)
            start = loop.time()
            await value.create_for_session("watchdog", OFFER, CONTEXT)
            await asyncio.wait_for(value.monitor.wait_closed(), .5)
            assert .02 <= loop.time() - start < .5
            assert socket.sent == [{"type": "session.close"}]
            assert guard.active is False

    asyncio.run(run())


def test_delegation_starts_are_deduplicated_and_third_requests_remote_close(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket = Socket()
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, Connector(socket))
            await value.create_for_session("delegations", OFFER, CONTEXT)
            for identifier in ("r1", "r1", "r2"):
                await socket.event({"type": "session.delegation.created", "target": "responses", "response_id": identifier})
            await asyncio.sleep(.01)
            assert socket.sent == []
            await socket.event({"type": "session.delegation.created", "target": "responses", "response_id": "r3"})
            await asyncio.wait_for(value.monitor.wait_closed(), .5)
            assert socket.sent == [{"type": "session.close"}]

    asyncio.run(run())


@pytest.mark.parametrize("event", ["not-json", "x" * 65_537, b"binary-audio-not-accepted"])
def test_invalid_or_oversized_event_closes_without_persisting_payload(tmp_path, event):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket = Socket()
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, Connector(socket))
            await value.create_for_session("invalid-event", OFFER, CONTEXT)
            await socket.incoming.put(event)
            await asyncio.wait_for(value.monitor.wait_closed(), .5)
            assert socket.sent == [{"type": "session.close"}]

    asyncio.run(run())


def test_bounded_event_count_closes_even_when_events_have_no_transcript(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket = Socket()
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, Connector(socket))
            await value.create_for_session("event-count", OFFER, CONTEXT)
            for _ in range(256):
                await socket.event({"type": "ignored"})
            await asyncio.wait_for(value.monitor.wait_closed(), .5)
            assert socket.sent == [{"type": "session.close"}]

    asyncio.run(run())


def test_connection_loss_keeps_budget_reserved_and_does_not_reconnect_or_recreate(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        socket = Socket(acknowledge=False)
        connector = Connector(socket)
        posts = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: posts.append(request) or response(request))) as client:
            value = provider(repo, client, guard, connector)
            await value.create_for_session("lost", OFFER, CONTEXT)
            await socket.incoming.put(ConnectionError("private-provider-error-do-not-log"))
            await asyncio.wait_for(value.monitor.wait_closed(), .5)
            assert guard.active is True
            assert socket.sent == [{"type": "session.close"}]
            assert len(posts) == len(connector.calls) == 1
            with pytest.raises(ProviderUnavailable):
                await value.create_for_session("another", OFFER, CONTEXT)
            assert len(posts) == 1

    asyncio.run(run())
    assert records(repo)[-1]["status"] == "closure_unconfirmed"


def test_stop_during_http_retains_late_remote_id_and_never_returns_answer(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        socket = Socket()

        async def delayed(request):
            entered.set()
            await release.wait()
            return response(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as client:
            value = provider(repo, client, guard, Connector(socket))
            pending = asyncio.create_task(value.create_for_session("late", OFFER, CONTEXT))
            await entered.wait()
            value.stop("late")
            release.set()
            with pytest.raises(ProviderUnavailable):
                await pending
            await value.shutdown()
            assert socket.sent == [{"type": "session.close"}]
            assert guard.active is False

    asyncio.run(run())
    assert records(repo)[-1]["status"] == "closed"


def test_cancellation_during_http_shields_cleanup_and_closes_late_session(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        socket = Socket()

        async def delayed(request):
            entered.set()
            await release.wait()
            return response(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as client:
            value = provider(repo, client, guard, Connector(socket))
            pending = asyncio.create_task(value.create_for_session("cancelled", OFFER, CONTEXT))
            await entered.wait()
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            release.set()
            await value.shutdown()
            assert socket.sent == [{"type": "session.close"}]
            assert guard.active is False

    asyncio.run(run())


def test_unconfirmed_close_reserves_budget_until_bounded_restart_attach_and_close(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def first():
        socket = Socket(acknowledge=False)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            value = provider(repo, client, guard, Connector(socket), close_timeout=.01)
            await value.create_for_session("restart", OFFER, CONTEXT)
            await value.shutdown()
            assert guard.active is True

    asyncio.run(first())
    assert records(repo)[-1]["status"] == "closure_unconfirmed"

    async def recover():
        socket = Socket()
        connector = Connector(socket)

        def forbidden(request):
            pytest.fail("Recovery must never POST a new voice session")

        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            value = provider(repo, client, guard, connector)
            await value.recover_remote()
            assert len(connector.calls) == 1
            assert socket.sent == [{"type": "session.close"}]
            assert guard.active is False

    asyncio.run(recover())
    assert repo.unfinished_monitors() == []


def test_disabled_restart_never_opens_sideband_from_saved_remote_id(tmp_path):
    repo, guard = repository(tmp_path), Guard()
    repo.monitor_event("local", "offline-reservation", NOW.isoformat(), "closure_unconfirmed", remote_id="saved")

    def forbidden(*args, **kwargs):
        pytest.fail("Disabled recovery must not access the network")

    value = OpenAILiveProvider(KEY, enabled=False, guard=guard, connect=forbidden)
    value.bind(repo, lambda: NOW)
    asyncio.run(value.recover_remote())
    assert len(records(repo)) == 1


def test_unknown_post_outcome_persists_reservation_and_never_retries(tmp_path):
    repo, guard = repository(tmp_path), Guard()
    posts = []

    def timeout(request):
        posts.append(request)
        raise httpx.ReadTimeout("private-error " + KEY)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
            value = provider(repo, client, guard, Connector(Socket()))
            with pytest.raises(TimeoutError):
                await value.create_for_session("unknown", OFFER, CONTEXT)
            with pytest.raises(ProviderUnavailable):
                await value.create_for_session("new", OFFER, CONTEXT)
            assert guard.active is True

    asyncio.run(run())
    assert len(posts) == 1
    assert repo.unfinished_monitors()[0]["remote_id"] is None


def test_context_limit_rejects_without_truncating_or_reserving(tmp_path):
    repo, guard = repository(tmp_path), Guard()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: pytest.fail("No HTTP allowed"))) as client:
            value = provider(repo, client, guard, Connector(Socket()))
            with pytest.raises(ProviderUnavailable):
                await value.create_for_session("large", OFFER, {"data": "x" * 32_769})
            assert guard.requests == []

    asyncio.run(run())
    assert records(repo) == []


@pytest.mark.parametrize("operation", ["UPDATE voice_monitor_events SET status='closed'", "DELETE FROM voice_monitor_events"])
def test_monitor_evidence_is_append_only(tmp_path, operation):
    repo = repository(tmp_path)
    repo.monitor_event("local", "offline-reservation", NOW.isoformat(), "reserved")
    with repo.database.connect() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(operation)


def test_usage_allowlist_rejects_text_negative_nonfinite_and_boolean_values():
    assert safe_usage({"usage": {"seconds": True, "active_seconds": -1, "paused_seconds": float("inf"), "transcript": KEY}}) is None
    assert safe_usage({"usage": {"seconds": 100, "active_seconds": 99, "paused_seconds": 1}}) == {
        "seconds": 100, "active_seconds": 99, "paused_seconds": 1}
