"""Read-only, frozen workstation evidence for voice. No paper service dependency."""
import asyncio
import copy
import hashlib
import json
import re
from datetime import timedelta

from backend.app.db.decisions import DecisionRepository, canonical_json
from backend.app.services.ai_interactions import InteractionService
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.voice_provider import LIVE_MODEL, OpenAILiveProvider, voice_provider_from_environment

MAX_SESSION_SECONDS = 300
TERMINAL = {"stopped", "expired", "interrupted", "provider_unavailable", "provider_timeout", "invalid_output"}


class VoiceFailure(Exception):
    def __init__(self, record, http_status):
        self.record, self.http_status = record, http_status


def safe_text(value):
    """Saved provider explanations are data; redact recognizable credential forms."""
    return re.sub(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}", "[credential redacted]", str(value))[:4000]


class VoiceService:
    def __init__(self, repository, decisions_repository, clock, provider=None, *, live_guard=None):
        self.repository, self.decisions, self.clock = repository, decisions_repository, clock
        self.provider = provider if provider is not None else voice_provider_from_environment(guard=live_guard)
        if isinstance(self.provider, OpenAILiveProvider):
            self.provider.bind(repository, clock, live_guard)

    def now(self):
        return aware_utc(self.clock())

    @staticmethod
    def fail(status, explanation, http_status):
        raise VoiceFailure({"status": status, "explanation": explanation, "read_only": True,
                            "execution_eligible": False}, http_status)

    def config(self):
        return {"provider": self.provider.name, "live_enabled": bool(getattr(self.provider, "live_enabled", False)),
                "model": self.provider.model, "supported_model": LIVE_MODEL,
                "max_session_seconds": 60 if isinstance(self.provider, OpenAILiveProvider) else MAX_SESSION_SECONDS, "read_only": True, "execution_eligible": False}

    def _context_on(self, connection, snapshot_id, decision_id):
        snapshot = DecisionRepository.get_snapshot_on(connection, snapshot_id)
        if snapshot is None:
            self.fail("missing_snapshot", "Saved snapshot does not exist", 404)
        original = dict(snapshot)
        original.pop("snapshot_id", None)
        if snapshot_id != "ds_" + hashlib.sha256(canonical_json(original).encode()).hexdigest():
            self.fail("invalid_snapshot", "Saved snapshot integrity check failed", 422)
        if snapshot.get("symbol") != "AAPL":
            self.fail("unsupported_symbol", "Only saved AAPL context is supported", 422)
        analyst, review = None, None
        if decision_id:
            row = connection.execute("SELECT * FROM ai_decisions WHERE decision_id=?", (decision_id,)).fetchone()
            if row is None:
                self.fail("missing_decision", "Saved decision does not exist", 404)
            if row["snapshot_id"] != snapshot_id:
                self.fail("snapshot_mismatch", "Decision does not belong to the selected snapshot", 422)
            analyst = {key: row[key] for key in ("decision_id", "created_at", "provider", "model", "status", "action", "quantity", "explanation", "provider_explanation", "evidence_reference")}
            for key in ("explanation", "provider_explanation"):
                if analyst[key] is not None:
                    analyst[key] = safe_text(analyst[key])
            row = connection.execute("SELECT payload_json FROM decision_reviews WHERE decision_id=?", (decision_id,)).fetchone()
            if row:
                stored = json.loads(row[0])
                if stored.get("snapshot_id") != snapshot_id:
                    self.fail("snapshot_mismatch", "Review does not belong to the selected snapshot", 422)
                review = {key: copy.deepcopy(stored.get(key)) for key in
                          ("review_id", "decision_id", "snapshot_id", "completed_at", "status", "reviewer", "python_validation", "rejection_reasons")}
                # Retain explanations, not raw provider envelopes.
                if isinstance(review.get("reviewer"), dict):
                    review["reviewer"] = {key: safe_text(value) if isinstance(value, str) else value
                                          for key, value in review["reviewer"].items()
                                          if key in ("provider", "model", "verdict", "reason", "explanation", "called")}
        account_id = snapshot["account_id"]
        account = connection.execute("SELECT * FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        orders = [dict(row) for row in connection.execute("SELECT * FROM paper_orders WHERE account_id=? ORDER BY id DESC LIMIT 30", (account_id,))]
        fills = [dict(row) for row in connection.execute(
            "SELECT f.*,p.side,p.symbol FROM paper_fills f JOIN paper_orders p ON p.id=f.order_id WHERE p.account_id=? ORDER BY f.order_id DESC LIMIT 30", (account_id,))]
        pnl = connection.execute("SELECT * FROM paper_pnl_history WHERE account_id=? ORDER BY id DESC LIMIT 1", (account_id,)).fetchone()
        outcomes = [dict(row) for row in connection.execute(
            "SELECT id,run_id,order_id,state,action,reason,updated_at,account_state_json FROM bot_steps WHERE decision_id=? ORDER BY rowid DESC", (decision_id,))] if decision_id else []
        for outcome in outcomes:
            outcome["account_state"] = json.loads(outcome.pop("account_state_json")) if outcome["account_state_json"] else None
        counts = {"orders": connection.execute("SELECT count(*) FROM paper_orders WHERE account_id=?", (account_id,)).fetchone()[0],
                  "fills": connection.execute("SELECT count(*) FROM paper_fills f JOIN paper_orders p ON p.id=f.order_id WHERE p.account_id=?", (account_id,)).fetchone()[0]}
        facts = InteractionService.facts(snapshot)
        return {"snapshot_id": snapshot_id, "decision_id": decision_id,
                "market_cutoff": snapshot["as_of"], "snapshot_created_at": snapshot["created_at"],
                "snapshot_expired_for_execution": self.now() >= parse_time(snapshot["expires_at"]),
                "verified_facts": facts, "analyst": analyst, "reviewer": review,
                "recorded_activity": {"captured_at": self.now().isoformat(),
                                      "label": "Saved account records at voice-context creation; may be later than the market snapshot",
                                      "account": dict(account) if account else None, "orders": orders, "fills": fills,
                                      "pnl": dict(pnl) if pnl else None, "bot_outcomes": outcomes,
                                      "counts": counts, "truncated": counts["orders"] > 30 or counts["fills"] > 30},
                "read_only": True, "execution_eligible": False,
                "context_label": "Frozen saved evidence, not current market data. No trading capability."}

    def context(self, snapshot_id, decision_id=None):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN")
            return self._context_on(connection, snapshot_id, decision_id)

    def _status_on(self, connection, session_id):
        record = self.repository.get_on(connection, session_id)
        event = self.repository.latest_on(connection, session_id)
        if record and self.now() >= parse_time(record["expires_at"]) and event and event["status"] not in TERMINAL:
            self.repository.event(connection, session_id, self.now().isoformat(), "expired", "Local voice session expired")
            event = self.repository.latest_on(connection, session_id)
            self._stop_remote(session_id)
        return record, event

    def _response(self, record, result=None):
        return {key: record[key] for key in ("session_id", "provider", "created_at", "expires_at", "context")} | {
            "mode": "mock" if record["provider"] == "mock" else "webrtc", "model": self.provider.model,
            "read_only": True, "execution_eligible": False,
            **(result or {"session": {"id": None}, "transport": {"type": "mock", "sdp": None}})}

    def get(self, session_id):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record, event = self._status_on(connection, session_id)
        if not record:
            self.fail("missing_session", "Voice session does not exist", 404)
        return {"session_id": session_id, "status": event["status"], "context": record["context"],
                "expires_at": record["expires_at"], "read_only": True, "execution_eligible": False}

    def _claim(self, request):
        digest = hashlib.sha256(canonical_json(request.model_dump()).encode()).hexdigest()
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record, event = self._status_on(connection, request.request_id)
            if event and event["status"] in TERMINAL:
                self.fail(event["status"], "Voice session has ended; explicitly Start a new session", 410 if event["status"] == "expired" else 409)
            if record:
                if digest != record["request_digest"]:
                    self.fail("conflict", "Voice request ID already belongs to different context", 409)
                if event["status"] == "active" and record["provider"] == "mock":
                    return record, True
                self.fail("conflict", "Voice session already requested; do not repeat an uncertain connection", 409)
            context = self._context_on(connection, request.snapshot_id, request.decision_id)
            if len(canonical_json(context).encode()) > 200_000:
                self.fail("context_too_large", "Saved context exceeds the voice evidence limit", 413)
            now = self.now()
            session_seconds = 60 if isinstance(self.provider, OpenAILiveProvider) else MAX_SESSION_SECONDS
            record = {"session_id": request.request_id, "snapshot_id": request.snapshot_id, "decision_id": request.decision_id,
                      "created_at": now.isoformat(), "expires_at": (now + timedelta(seconds=session_seconds)).isoformat(),
                      "provider": self.provider.name, "request_digest": digest, "context": context}
            self.repository.insert_on(connection, record)
            self.repository.event(connection, request.request_id, now.isoformat(), "creating", "Read-only voice context frozen")
        return record, False

    def _finish(self, session_id, status, explanation):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record, event = self._status_on(connection, session_id)
            if event and event["status"] in TERMINAL:
                self.fail(event["status"], "Voice session ended before connection completed", 410 if event["status"] == "expired" else 409)
            self.repository.event(connection, session_id, self.now().isoformat(), status, explanation)

    async def create(self, request):
        try:
            return await self._create(request)
        except VoiceFailure as error:
            if error.record["status"] == "expired":
                # Persist expiry outside the rolled-back claim/finalization transaction.
                # Stop's terminal-state check preserves a concurrently committed Stop.
                await asyncio.to_thread(self.stop, request.request_id, "expired")
            raise

    async def _create(self, request):
        record, cached = await asyncio.to_thread(self._claim, request)
        if cached:
            return self._response(record)
        try:
            if self.provider.name != "mock" and (not getattr(self.provider, "live_enabled", False) or not request.sdp):
                raise RuntimeError("disabled")
            timeout = min(30.0, max(0.05, float(getattr(self.provider, "timeout_seconds", 10))))
            create = (self.provider.create_for_session(record["session_id"], request.sdp, copy.deepcopy(record["context"]))
                      if isinstance(self.provider, OpenAILiveProvider) else
                      self.provider.create(request.sdp, copy.deepcopy(record["context"])))
            raw = await asyncio.wait_for(create, timeout)
        except asyncio.CancelledError:
            await asyncio.shield(asyncio.to_thread(self.stop, record["session_id"], "interrupted"))
            raise
        except (asyncio.TimeoutError, TimeoutError):
            self._stop_remote(record["session_id"])
            await asyncio.to_thread(self._finish, record["session_id"], "provider_timeout", "Voice provider timed out")
            self.fail("provider_timeout", "Voice provider timed out", 504)
        except Exception:
            self._stop_remote(record["session_id"])
            await asyncio.to_thread(self._finish, record["session_id"], "provider_unavailable", "Voice provider unavailable or disabled")
            self.fail("provider_unavailable", "Voice provider unavailable or disabled", 503)
        try:
            # Strictly allowlist the response. Never persist or forward arbitrary fields.
            mode = "mock" if record["provider"] == "mock" else "webrtc"
            sid, transport = raw["session"]["id"], raw["transport"]
            if not isinstance(transport, dict):
                raise ValueError()
            if mode == "mock":
                if sid is not None or transport != {"type": "mock", "sdp": None}:
                    raise ValueError()
            elif (not isinstance(sid, str) or not sid or len(sid) > 256 or transport.get("type") != "webrtc" or
                  not isinstance(transport.get("sdp"), str) or not transport["sdp"].startswith("v=0") or
                  "m=audio " not in transport["sdp"] or len(transport["sdp"].encode()) > 65_536):
                raise ValueError()
            result = {"session": {"id": sid}, "transport": {"type": mode, "sdp": transport["sdp"]}}
        except (KeyError, TypeError, ValueError):
            self._stop_remote(record["session_id"])
            await asyncio.to_thread(self._finish, record["session_id"], "invalid_output", "Voice provider returned an invalid session")
            self.fail("invalid_output", "Voice provider returned an invalid session", 422)
        try:
            await asyncio.to_thread(self._finish, record["session_id"], "active", "Mock session active; no audio" if mode == "mock" else "WebRTC answer issued; browser connection unverified")
        except BaseException:
            self._stop_remote(record["session_id"])
            raise
        return self._response(record, result)

    def stop(self, session_id, reason="stopped"):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            event = self.repository.latest_on(connection, session_id)
            if not event or event["status"] not in TERMINAL:
                self.repository.event(connection, session_id, self.now().isoformat(), reason, "Local voice session ended; remote finalization is not attested")
        self._stop_remote(session_id)
        return {"session_id": session_id, "status": "stopped" if reason == "stopped" else reason,
                "read_only": True, "execution_eligible": False, "provider_finalization_verified": False}

    def _stop_remote(self, session_id):
        if isinstance(self.provider, OpenAILiveProvider):
            self.provider.stop(session_id)

    async def recover_remote(self):
        if isinstance(self.provider, OpenAILiveProvider):
            await self.provider.recover_remote()

    async def shutdown(self):
        if isinstance(self.provider, OpenAILiveProvider):
            await self.provider.shutdown()

    def recover_incomplete(self):
        with self.repository.database.connect() as connection:
            sessions = connection.execute("SELECT session_id FROM voice_sessions").fetchall()
        for row in sessions:
            self.stop(row[0], "interrupted")

    def question(self, session_id, question):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record, event = self._status_on(connection, session_id)
        if record is None:
            self.fail("missing_session", "Voice session does not exist", 404)
        if event["status"] != "active":
            self.fail(event["status"], "Voice session is not active", 410 if event["status"] == "expired" else 409)
        if record["provider"] != "mock":
            self.fail("mock_only", "Text simulation is available only for mock voice sessions", 409)
        context = record["context"]
        text = question.lower()
        if any(word in text for word in ("execute", "place", "buy ", "sell ", "start bot", "stop bot", "close position")):
            answer = "Voice is read-only. No order, bot or account change was performed."
        elif any(word in text for word in ("account", "cash", "position", "profit", "p&l", "fill", "trade", "happened")):
            activity = context["recorded_activity"]
            account = activity["account"]
            if account:
                answer = f"Saved account at {activity['captured_at']}: cash ${account['cash_micros'] / 1_000_000:,.2f}, {account['shares']} AAPL shares, {activity['counts']['fills']} recorded fills."
            else:
                answer = "Saved account state is unavailable."
            if activity["pnl"]:
                pnl = activity["pnl"]
                answer += f" Recorded realized P&L ${float(pnl['realized_micros']) / 1_000_000:,.2f}, unrealized P&L ${float(pnl['unrealized_micros']) / 1_000_000:,.2f}; valuation source {pnl['price_source']}, time {pnl['price_time']}."
            else:
                answer += " No recorded P&L valuation is available."
            if context["decision_id"] and not activity["bot_outcomes"]:
                answer += " No bot execution is linked to this selected decision."
        elif any(word in text for word in ("decid", "agent", "review", "sma", "signal", "symbol", "crossover")):
            sma = context["verified_facts"]["sma"]
            answer = f"Saved AAPL context through {context['market_cutoff']}: short SMA {sma['short']}, long SMA {sma['long']}, crossover {sma['crossover'] or 'none'}."
            analyst, review = context["analyst"], context["reviewer"]
            answer += (f" Analyst proposed {analyst['action'] or 'no valid action'}; validation status {analyst['status']}." if analyst else " No analyst decision selected.")
            answer += (f" Independent review status {review['status']}." if review else " No completed independent review recorded.")
        else:
            answer = "That information is unavailable in this saved workstation record. No current market lookup or trading action was performed."
        return {"provider": "mock", "grounded_answer": answer, "evidence_refs": [context["snapshot_id"]] + ([context["decision_id"]] if context["decision_id"] else []),
                "read_only": True, "execution_eligible": False}
