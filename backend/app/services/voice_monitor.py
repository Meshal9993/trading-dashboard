"""Bounded server-only GPT-Live sideband supervision; never retain media or text."""
import asyncio
import json
import math
import logging
from dataclasses import dataclass, field
from urllib.parse import quote

import websockets

from backend.app.services.decision_provider import ProviderUnavailable

MAX_LIVE_SECONDS = 60
MAX_EVENTS = 256
MAX_EVENT_BYTES = 65_536
MAX_DELEGATIONS = 3
CLOSE_TIMEOUT_SECONDS = 5
ATTACH_TIMEOUT_SECONDS = 10
ATTACH_ENDPOINT = "wss://api.openai.com/v1/live/sessions/{session_id}/attach"


def safe_usage(event):
    """Keep documented duration accounting only; discard provider text/envelopes."""
    raw = event.get("usage")
    if not isinstance(raw, dict):
        return None
    result = {}
    for name in ("seconds", "active_seconds", "paused_seconds"):
        value = raw.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 86_400:
            result[name] = value
    return result or None


@dataclass
class MonitoredSession:
    local_id: str
    remote_id: str
    reservation_id: str
    ready: asyncio.Future
    close_requested: asyncio.Event = field(default_factory=asyncio.Event)
    closed: bool = False
    task: object = None


class VoiceMonitor:
    def __init__(self, repository, clock, api_key, guard, *, connect=None,
                 max_seconds=MAX_LIVE_SECONDS, close_timeout=CLOSE_TIMEOUT_SECONDS):
        self.repository, self.clock, self._api_key, self.guard = repository, clock, api_key, guard
        self.connect = connect or websockets.connect
        self.max_seconds = min(MAX_LIVE_SECONDS, max(0.01, float(max_seconds)))
        self.close_timeout = min(CLOSE_TIMEOUT_SECONDS, max(0.01, float(close_timeout)))
        self.sessions, self.pending_stops, self.deadlines = {}, set(), {}
        self.loop = None
        self._socket_logger = logging.Logger("voice-sideband-private", level=logging.CRITICAL + 1)

    def audit(self, local_id, reservation_id, status, remote_id=None, metadata=None):
        self.repository.monitor_event(local_id, reservation_id, self.clock().isoformat(), status,
                                      remote_id=remote_id, metadata=metadata)

    def reserved(self, local_id, reservation_id):
        self.deadlines[local_id] = asyncio.get_running_loop().time() + self.max_seconds
        self.audit(local_id, reservation_id, "reserved")

    async def attach(self, local_id, remote_id, reservation_id, *, recovering=False):
        self.loop = asyncio.get_running_loop()
        # Persist the identifier before opening a sideband or returning an answer.
        self.audit(local_id, reservation_id, "remote_created", remote_id)
        state = MonitoredSession(local_id, remote_id, reservation_id, self.loop.create_future())
        self.sessions[local_id] = state
        if recovering or local_id in self.pending_stops:
            state.close_requested.set()
        state.task = asyncio.create_task(self._run(state), name="voice-sideband")
        try:
            await asyncio.wait_for(asyncio.shield(state.ready), ATTACH_TIMEOUT_SECONDS)
        except BaseException:
            state.close_requested.set()
            raise
        if state.close_requested.is_set():
            raise ProviderUnavailable("Voice session ended before connection completed")
        return state

    def stop(self, local_id):
        self.pending_stops.add(local_id)
        state = self.sessions.get(local_id)
        if state is not None and self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(state.close_requested.set)

    def _finish(self, state, status, *, usage=None):
        self.audit(state.local_id, state.reservation_id, status, state.remote_id,
                   {"usage": usage, "cost_known": False} if usage else {"cost_known": False})
        if status == "closed":
            self.guard.finish(state.reservation_id, "closed", usage=usage, cost=None, server_confirmed=True)
        else:
            self.guard.finish(state.reservation_id, "uncertain")

    async def _run(self, state):
        loop = asyncio.get_running_loop()
        deadline = self.deadlines.get(state.local_id, loop.time() + self.max_seconds)
        closed = False
        socket = None
        try:
            # An opaque ID is one URL path component, never a provider-supplied URL.
            endpoint = ATTACH_ENDPOINT.format(session_id=quote(state.remote_id, safe=""))
            async with self.connect(endpoint, additional_headers={"Authorization": "Bearer " + self._api_key},
                                    open_timeout=ATTACH_TIMEOUT_SECONDS, close_timeout=self.close_timeout,
                                    max_size=MAX_EVENT_BYTES, max_queue=4, compression=None,
                                    proxy=None, logger=self._socket_logger) as socket:
                self.audit(state.local_id, state.reservation_id, "attached", state.remote_id)
                if not state.ready.done():
                    state.ready.set_result(True)
                events, delegations, close_sent = 0, set(), False
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        state.close_requested.set()
                    if state.close_requested.is_set() and not close_sent:
                        await asyncio.wait_for(socket.send(json.dumps({"type": "session.close"})), self.close_timeout)
                        close_sent = True
                        deadline = loop.time() + self.close_timeout
                        self.audit(state.local_id, state.reservation_id, "close_requested", state.remote_id)
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError()
                    receive = asyncio.create_task(socket.recv())
                    stopper = asyncio.create_task(state.close_requested.wait()) if not close_sent else None
                    try:
                        done, _ = await asyncio.wait([receive] + ([stopper] if stopper else []),
                                                     timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                        if receive not in done:
                            if not done:
                                if close_sent:
                                    raise TimeoutError()
                                state.close_requested.set()
                            continue
                        raw = receive.result()
                    finally:
                        for task in (receive, stopper):
                            if task and not task.done():
                                task.cancel()
                        await asyncio.gather(*(task for task in (receive, stopper) if task), return_exceptions=True)
                    if not isinstance(raw, str) or len(raw.encode()) > MAX_EVENT_BYTES:
                        state.close_requested.set()
                        continue
                    try:
                        event = json.loads(raw)
                        if not isinstance(event, dict):
                            raise ValueError()
                    except (ValueError, TypeError):
                        state.close_requested.set()
                        continue
                    kind = event.get("type")
                    # Reflected media/transcripts are frequent and irrelevant to
                    # supervision. Drop them without storing or counting chunks
                    # as control work; the monotonic duration cap still applies.
                    if kind in {"session.input_audio.append", "session.output_audio.delta",
                                "session.input_transcript.delta", "session.output_transcript.delta"}:
                        continue
                    events += 1
                    if kind == "session.closed":
                        state.closed, closed = True, True
                        self._finish(state, "closed", usage=safe_usage(event))
                        return
                    # Count only delegation starts; never retain their payloads.
                    if kind == "session.delegation.created" and event.get("target") == "responses":
                        identifier = event.get("response_id") or event.get("delegation_id") or event.get("event_id")
                        if not isinstance(identifier, str) or not identifier or len(identifier) > 256:
                            state.close_requested.set()
                        else:
                            delegations.add(identifier)
                            if len(delegations) >= MAX_DELEGATIONS:
                                state.close_requested.set()
                    if events >= MAX_EVENTS or kind == "error":
                        state.close_requested.set()
        except asyncio.CancelledError:
            raise
        except Exception:
            # No exception strings, provider payloads, SDP, audio or transcript logs.
            pass
        finally:
            if not state.ready.done():
                state.ready.set_exception(ProviderUnavailable("Live voice monitor is unavailable"))
            if not closed:
                # Attempt close even when recv reports a disconnect. An unsuccessful
                # send is deliberately not proof of remote finalization.
                if socket is not None:
                    try:
                        await asyncio.wait_for(socket.send(json.dumps({"type": "session.close"})), self.close_timeout)
                    except Exception:
                        pass
                self._finish(state, "closure_unconfirmed")

    async def recover(self):
        # One attach+close attempt per startup, never a new paid session POST.
        for record in self.repository.unfinished_monitors(include_closed=True):
            local_id, reservation_id = record["session_id"], record["reservation_id"]
            if record["status"] == "closed":
                usage = json.loads(record["metadata_json"]).get("usage")
                self.guard.finish(reservation_id, "closed", usage=usage, cost=None, server_confirmed=True)
                continue
            if not record["remote_id"]:
                self.guard.finish(reservation_id, "uncertain")
                continue
            try:
                await self.attach(local_id, record["remote_id"], reservation_id, recovering=True)
            except Exception:
                pass
        await self.wait_closed()

    async def wait_closed(self):
        tasks = [state.task for state in self.sessions.values() if state.task and not state.task.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self):
        for local_id in list(self.sessions):
            self.stop(local_id)
        await self.wait_closed()
