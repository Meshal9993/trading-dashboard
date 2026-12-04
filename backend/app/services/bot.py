"""Completed-candle automation restricted to the existing simulated paper ledger."""
import asyncio
import json
import logging
import sqlite3
from datetime import timedelta
from uuid import uuid4

from backend.app.db.decisions import canonical_json
from backend.app.schemas.ai_interaction import VisionRequest
from backend.app.schemas.decision import SnapshotRequest
from backend.app.schemas.review import ReviewRequest
from backend.app.services.ai_interactions import InteractionFailure
from backend.app.services.decisions import DecisionFailure
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.reviews import ReviewFailure
from backend.app.services.sma import with_sma

logger = logging.getLogger(__name__)
CAPTURE_TIMEOUT = timedelta(seconds=30)
TERMINAL_STATES = {"filled", "skipped", "interrupted"}


class BotFailure(Exception):
    def __init__(self, record, http_status):
        self.record, self.http_status = record, http_status


class BotService:
    def __init__(self, repository, decisions, interactions, reviews, paper, clock, verification_guard=None):
        from backend.app.services.bot_execution import BotExecution
        self.repository, self.decisions, self.interactions, self.reviews = repository, decisions, interactions, reviews
        self.paper, self.clock = paper, clock
        self.verification_guard = verification_guard
        self.execution = BotExecution(repository, decisions, reviews, paper, clock, verification_guard)
        paper.order_guard, paper.order_outcome = self.execution.guard, self.execution.outcome

    def now(self):
        return aware_utc(self.clock()).isoformat()

    @staticmethod
    def _fail(message, http_status=409, status="conflict"):
        raise BotFailure({"status": status, "explanation": message, "simulation_only": True}, http_status)

    def _history(self, account_id, config):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN")
            account = self.paper.repository.account(connection, account_id)
            if account is None:
                self._fail("Simulated account does not exist", 404, "missing_account")
            market_clock = self.paper._market_clock(connection, account)
            rows = self.decisions.raw.arrivals(through_sequence=account["cursor"] if account_id != "live" else None,
                                               transaction=connection)
            history = self.decisions.history.calculate(symbol="AAPL", timeframe=config["timeframe"],
                                                       as_of=market_clock, dataset="raw", arrivals=rows)
            return with_sma(history, (config["short_period"], config["long_period"])), market_clock, dict(account)

    def start(self, request):
        if self.verification_guard is not None and self.verification_guard.enabled:
            self._fail("Paper automation remains stopped during live-provider verification", 409, "verification_mode")
        config = request.model_dump(exclude={"request_id"})
        try:
            history, market_clock, _ = self._history(request.account_id, config)
            baseline = next((candle["timestamp"] for candle, state in reversed(list(zip(history["candles"], history["metadata"])))
                             if state["is_complete"]), None)
        except ValueError:
            # An unavailable tape leaves the bot waiting; it never invents a bar.
            baseline, market_clock = None, aware_utc(self.clock())
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT * FROM bot_start_requests WHERE request_id=?", (request.request_id,)).fetchone()
            if previous:
                if json.loads(previous["config_json"]) != config:
                    self._fail("Start request ID already belongs to different settings")
                run = self.repository.get_run_on(connection, previous["run_id"])
            else:
                active = connection.execute("SELECT * FROM bot_runs WHERE account_id=? AND state='running'",
                                            (request.account_id,)).fetchone()
                run = self.repository.decode_run(active)
                if run and run["config"] != config:
                    self._fail("Stop the active bot before changing its settings")
                if run is None:
                    if self.paper.repository.account(connection, request.account_id) is None:
                        self._fail("Simulated account does not exist", 404, "missing_account")
                    generation = connection.execute("SELECT coalesce(max(generation),0)+1 FROM bot_runs WHERE account_id=?",
                                                    (request.account_id,)).fetchone()[0]
                    run_id, now = str(uuid4()), self.now()
                    strategy = f"sma-ai-v1:{request.short_period}:{request.long_period}"
                    connection.execute(
                        """INSERT INTO bot_runs(id,request_id,account_id,strategy,symbol,timeframe,config_json,state,generation,
                                               started_at,market_started_at,baseline_candle,last_candle,reason)
                           VALUES (?,?,?,?,?,?,?,'running',?,?,?,?,?,'waiting_for_new_completed_candle')""",
                        (run_id, request.request_id, request.account_id, strategy, "AAPL", request.timeframe,
                         canonical_json(config), generation, now, market_clock.isoformat(), baseline, baseline))
                    self.repository.event(connection, run_id, None, "started", now,
                                          {"config": config, "baseline_candle": baseline, "simulation_only": True})
                    run = self.repository.get_run_on(connection, run_id)
                connection.execute("INSERT INTO bot_start_requests(request_id,run_id,config_json) VALUES (?,?,?)",
                                   (request.request_id, run["id"], canonical_json(config)))
        return self.status(request.account_id)

    def stop(self, run_id, reason="user_stop"):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            run = self.repository.get_run_on(connection, run_id)
            if run is None:
                self._fail("Bot run does not exist", 404, "missing_run")
            now = self.now()
            if run["state"] == "running":
                connection.execute("UPDATE bot_runs SET state='stopped',generation=generation+1,stopped_at=?,reason=? WHERE id=?",
                                   (now, reason, run_id))
                self.repository.event(connection, run_id, None, "stopped", now, {"reason": reason})
            self.execution.cancel_run(connection, run, reason)
            for row in connection.execute("SELECT id FROM bot_steps WHERE run_id=? AND state IN ('awaiting_image','analyzing')",
                                          (run_id,)).fetchall():
                self.repository.update_step(connection, row["id"], state="interrupted" if reason.startswith("backend_") else "skipped",
                                            reason=reason, updated_at=now)
                self.repository.event(connection, run_id, row["id"], "interrupted" if reason.startswith("backend_") else "skipped",
                                      now, {"reason": reason})
        return self.status(run["account_id"])

    def recover_incomplete(self):
        with self.repository.database.connect() as connection:
            rows = connection.execute(
                """SELECT DISTINCT r.id FROM bot_runs r LEFT JOIN bot_steps s ON s.run_id=r.id
                   WHERE r.state='running' OR s.state IN ('awaiting_image','analyzing','order_pending')""").fetchall()
        for row in rows:
            self.stop(row["id"], "backend_restart")
        return len(rows)

    def shutdown(self):
        for run in self.repository.running():
            self.stop(run["id"], "backend_shutdown")

    def _enrich_step(self, step):
        if step is None:
            return None
        result = dict(step, simulation_only=True)
        result["decision"] = self.decisions.get_decision(step["decision_id"]) if step["decision_id"] else None
        result["review"] = self.reviews.get_review(step["review_id"]) if step["review_id"] else None
        return result

    def status(self, account_id="live"):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN")
            if self.paper.repository.account(connection, account_id) is None:
                self._fail("Simulated account does not exist", 404, "missing_account")
            account = self.paper._snapshot(connection, account_id)
            run = self.repository.decode_run(connection.execute(
                "SELECT * FROM bot_runs WHERE account_id=? ORDER BY rowid DESC LIMIT 1", (account_id,)).fetchone())
            steps = [self.repository.decode_step(row) for row in connection.execute(
                "SELECT * FROM bot_steps WHERE account_id=? ORDER BY rowid DESC LIMIT 30", (account_id,))]
            pending = (connection.execute(
                "SELECT * FROM bot_steps WHERE run_id=? AND state='awaiting_image' AND snapshot_id IS NOT NULL ORDER BY rowid LIMIT 1",
                (run["id"],)).fetchone() if run and run["state"] == "running" else None)
            snapshot = (self.decisions.repository.get_snapshot_on(connection, pending["snapshot_id"]) if pending else None)
        return {"simulation_only": True, "run": run, "steps": [self._enrich_step(step) for step in steps], "account": account,
                "pending_step": {"step_id": pending["id"], "snapshot": snapshot} if pending else None}

    def _skip(self, step_id, reason, state="skipped"):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            step = self.repository.get_step_on(connection, step_id)
            if step is None:
                self._fail("Bot step does not exist", 404, "missing_step")
            if step["state"] not in TERMINAL_STATES and step["state"] != "order_pending":
                self.repository.update_step(connection, step_id, state=state, reason=reason, updated_at=self.now())
                self.repository.event(connection, step["run_id"], step_id, state, self.now(), {"reason": reason})
            result = self.repository.get_step_on(connection, step_id)
        return self._enrich_step(result)

    def capture_failure(self, step_id, reason="capture_failed"):
        with self.repository.database.connect() as connection:
            step = self.repository.get_step_on(connection, step_id)
        if step is None:
            self._fail("Bot step does not exist", 404, "missing_step")
        if step["state"] == "awaiting_image":
            return self._skip(step_id, reason)
        return self._enrich_step(step)

    def discover_all(self):
        if self.verification_guard is not None and self.verification_guard.enabled:
            for run in self.repository.running():
                self.stop(run["id"], "live_verification")
            return
        for run in self.repository.running():
            now = aware_utc(self.clock())
            with self.repository.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                self.execution.expire_pending(connection, run)
            with self.repository.database.connect() as connection:
                old = connection.execute("SELECT id,created_at FROM bot_steps WHERE run_id=? AND state='awaiting_image'",
                                         (run["id"],)).fetchall()
            for step in old:
                if now - parse_time(step["created_at"]) > CAPTURE_TIMEOUT:
                    self._skip(step["id"], "capture_timeout")
            try:
                history, _, account = self._history(run["account_id"], run["config"])
            except (ValueError, BotFailure):
                continue
            complete = [(candle, metadata, point) for candle, metadata, point in
                        zip(history["candles"], history["metadata"], history["sma"]["points"])
                        if metadata["is_complete"] and parse_time(metadata["interval_end"]) > parse_time(run["market_started_at"])
                        and (run["last_candle"] is None or candle["timestamp"] > run["last_candle"])]
            for index, (candle, metadata, point) in enumerate(complete):
                step = self.repository.claim_step(run, candle["timestamp"], self.now())
                if step is None:
                    continue
                if index != len(complete) - 1:
                    self._skip(step["id"], "completed_interval_missed_before_capture")
                    continue
                quantity = (run["config"]["buy_quantity"] if point["crossover"] == "up" else
                            (account["shares"] if run["config"]["sell_all"] and account["shares"] else run["config"]["sell_quantity"])
                            if point["crossover"] == "down" else 1)
                if not 1 <= quantity <= 1_000_000:
                    self._skip(step["id"], "unsafe_configured_quantity")
                    continue
                try:
                    snapshot = self.decisions.create_snapshot(SnapshotRequest(
                        account_id=run["account_id"], timeframe=run["timeframe"], short_period=run["config"]["short_period"],
                        long_period=run["config"]["long_period"], order_quantity=quantity))
                except DecisionFailure as error:
                    self._attach(step["id"], {"decision_id": error.record["decision_id"]}, "snapshot_failed", run["generation"])
                    self._skip(step["id"], "snapshot_" + error.record["status"])
                    continue
                if snapshot["candle"]["timestamp"] != candle["timestamp"]:
                    self._skip(step["id"], "snapshot_candle_changed_before_capture")
                    continue
                with self.repository.database.connect() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    current = self.repository.get_step_on(connection, step["id"])
                    active = self.repository.get_run_on(connection, run["id"])
                    if active["state"] == "running" and active["generation"] == run["generation"] and current["state"] == "awaiting_image":
                        self.repository.update_step(connection, step["id"], snapshot_id=snapshot["snapshot_id"], updated_at=self.now())
                        self.repository.event(connection, run["id"], step["id"], "snapshot_frozen", self.now(),
                                              {"snapshot_id": snapshot["snapshot_id"], "crossover": snapshot["sma"]["crossover"]})

    async def run(self):
        while True:
            try:
                await asyncio.to_thread(self.discover_all)
            except (sqlite3.Error, ValueError, BotFailure):
                logger.warning("Simulated bot discovery unavailable; execution remains guarded")
            await asyncio.sleep(.5)

    def _attach(self, step_id, fields, kind, generation):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            step = self.repository.get_step_on(connection, step_id)
            run = self.repository.get_run_on(connection, step["run_id"])
            permitted = ("awaiting_image", "analyzing") if kind == "snapshot_failed" else ("analyzing",)
            active = run["state"] == "running" and run["generation"] == generation and step["state"] in permitted
            self.repository.update_step(connection, step_id, updated_at=self.now(), **fields)
            self.repository.event(connection, step["run_id"], step_id, kind, self.now(), dict(fields, ignored_after_stop=not active))
            return active

    async def analyze(self, step_id, image_data_url):
        try:
            return await self._analyze(step_id, image_data_url)
        except asyncio.CancelledError:
            # A lost client/request must not leave an analysis permanently active.
            # Already queued/filled work retains its committed state; Stop still
            # uses the database generation guard to cancel pending executions.
            try:
                await asyncio.shield(asyncio.to_thread(self._skip, step_id, "analysis_interrupted", "interrupted"))
            except (sqlite3.Error, BotFailure):
                logger.warning("Interrupted bot audit unavailable; startup recovery will fail it closed")
            raise

    async def _analyze(self, step_id, image_data_url):
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            step = self.repository.get_step_on(connection, step_id)
            if step is None:
                self._fail("Bot step does not exist", 404, "missing_step")
            run = self.repository.get_run_on(connection, step["run_id"])
            if step["state"] == "analyzing":
                self._fail("This candle is already being analyzed", 409, "in_progress")
            if step["state"] != "awaiting_image":
                result = step
            elif run["state"] != "running" or not step["snapshot_id"]:
                self._fail("Bot is stopped or its frozen capture is not ready")
            elif aware_utc(self.clock()) - parse_time(step["created_at"]) > CAPTURE_TIMEOUT:
                self.repository.update_step(connection, step_id, state="skipped", reason="capture_timeout", updated_at=self.now())
                self.repository.event(connection, run["id"], step_id, "skipped", self.now(), {"reason": "capture_timeout"})
                result = self.repository.get_step_on(connection, step_id)
            else:
                self.repository.update_step(connection, step_id, state="analyzing", updated_at=self.now())
                self.repository.event(connection, run["id"], step_id, "analysis_started", self.now(), {})
                result = None
        if result is not None:
            return self._enrich_step(result)
        snapshot = await asyncio.to_thread(self.decisions.get_snapshot, step["snapshot_id"])
        try:
            vision = await self.interactions.analyze(VisionRequest(snapshot_id=step["snapshot_id"], image_data_url=image_data_url))
        except InteractionFailure as error:
            await asyncio.to_thread(self._attach, step_id, {"vision_id": error.record["analysis_id"]}, "vision_failed", run["generation"])
            return await asyncio.to_thread(self._skip, step_id, "vision_" + error.record["status"])
        if not await asyncio.to_thread(self._attach, step_id, {"vision_id": vision["analysis_id"]}, "vision", run["generation"]):
            return await asyncio.to_thread(self._enrich_step, self.repository.get_step(step_id))
        try:
            analyst = await self.decisions.request(step["snapshot_id"])
        except DecisionFailure as error:
            analyst = error.record
        if not await asyncio.to_thread(self._attach, step_id, {"decision_id": analyst["decision_id"], "action": analyst["action"]},
                                       "analyst", run["generation"]):
            return await asyncio.to_thread(self._enrich_step, self.repository.get_step(step_id))
        if analyst["action"] is None:
            return await asyncio.to_thread(self._skip, step_id, "analyst_" + analyst["status"])
        try:
            review = await self.reviews.review(ReviewRequest(decision_id=analyst["decision_id"], vision_id=vision["analysis_id"]))
        except ReviewFailure as error:
            review = error.record
        if not await asyncio.to_thread(self._attach, step_id, {"review_id": review["review_id"]}, "review", run["generation"]):
            return await asyncio.to_thread(self._enrich_step, self.repository.get_step(step_id))
        if analyst["status"] != "valid" or review.get("final_status") != "approved" or not review.get("python_validation", {}).get("valid"):
            return await asyncio.to_thread(self._skip, step_id, "review_" + review["status"])
        if analyst["action"] == "HOLD":
            return await asyncio.to_thread(self._skip, step_id, "hold_no_trade")
        expected_cross = "up" if analyst["action"] == "BUY" else "down"
        if snapshot["sma"]["crossover"] != expected_cross:
            return await asyncio.to_thread(self._skip, step_id, "sma_ai_disagreement")
        return await asyncio.to_thread(self._enqueue, step_id, analyst, review, snapshot, run["generation"])

    def _enqueue(self, step_id, analyst, review, snapshot, generation):
        from backend.app.services.bot_execution import BotExecutionRejected
        try:
            with self.repository.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                step = self.repository.get_step_on(connection, step_id)
                run = self.repository.get_run_on(connection, step["run_id"])
                if run["state"] != "running" or run["generation"] != generation or step["state"] != "analyzing":
                    return self._enrich_step(step)
                self.execution.enqueue(connection, step, analyst, review, snapshot, run)
        except BotExecutionRejected as error:
            return self._skip(step_id, str(error))
        return self._enrich_step(self.repository.get_step(step_id))
