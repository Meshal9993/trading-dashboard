"""Transactional authorization overlay for simulated bot orders only.

The decision/review audits remain read-only. Explicitly started automation and
these current transaction checks are additionally required to queue or fill an
order through the existing paper execution function.
"""
import hashlib
import json
from uuid import NAMESPACE_URL, uuid5

from pydantic import ValidationError

from backend.app.db.decisions import DecisionRepository, canonical_json
from backend.app.db.raw_observations import SOURCE
from backend.app.schemas.decision import ProviderDecision
from backend.app.schemas.paper import PaperOrderRequest
from backend.app.schemas.review import ReviewerReply
from backend.app.services.decisions import DecisionService, MAX_CANDLE_AGE
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.paper import iso_utc
from backend.app.services.reviews import ReviewService


class BotExecutionRejected(ValueError):
    """A safe, auditable skip; no simulated order should be created."""


class BotExecution:
    def __init__(self, repository, decisions, reviews, paper, clock, verification_guard=None):
        self.repository, self.decisions, self.reviews = repository, decisions, reviews
        self.paper, self.clock = paper, clock
        self.verification_guard = verification_guard

    @staticmethod
    def _row(connection, table, identity, field="id"):
        row = connection.execute(f"SELECT * FROM {table} WHERE {field}=?", (identity,)).fetchone()
        return dict(row) if row else None

    def _load(self, connection, step):
        try:
            return self._load_unchecked(connection, step)
        except BotExecutionRejected:
            raise
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise BotExecutionRejected("Saved bot approval evidence is malformed") from None

    def _load_unchecked(self, connection, step):
        snapshot = DecisionRepository.get_snapshot_on(connection, step["snapshot_id"])
        analyst = self._row(connection, "ai_decisions", step["decision_id"], "decision_id")
        reviewed = self._row(connection, "decision_reviews", step["review_id"], "review_id")
        if snapshot is None or analyst is None or reviewed is None:
            raise BotExecutionRejected("Saved snapshot, analyst or independent review is missing")
        analyst["provider_output"] = json.loads(analyst.pop("provider_output_json") or "null")
        analyst["validation_errors"] = json.loads(analyst.pop("validation_errors_json"))
        review = json.loads(reviewed["payload_json"])
        errors = ReviewService._snapshot_errors(snapshot)
        if errors:
            raise BotExecutionRejected("Frozen evidence failed Python validation: " + "; ".join(errors))
        if (analyst["status"] != "valid" or analyst["snapshot_id"] != snapshot["snapshot_id"] or
                analyst["evidence_reference"] != "/api/decision-snapshots/" + snapshot["snapshot_id"]):
            raise BotExecutionRejected("Analyst did not validate this exact frozen snapshot")
        try:
            proposal = ProviderDecision.model_validate(analyst["provider_output"])
            stored_proposal = ProviderDecision(action=analyst["action"], quantity=analyst["quantity"],
                                               explanation=analyst["provider_explanation"])
            response = ReviewerReply.model_validate(review["reviewer"]["response"])
        except (ValidationError, KeyError, TypeError, ValueError):
            raise BotExecutionRejected("Saved analyst or reviewer response is malformed") from None
        if proposal != stored_proposal or proposal.action not in ("BUY", "SELL"):
            raise BotExecutionRejected("Only matching supported BUY or SELL proposals can create a simulated order")
        errors = DecisionService._validate_proposal(proposal, snapshot)
        if errors:
            raise BotExecutionRejected("; ".join(errors))
        if (review["review_id"] != step["review_id"] or review["decision_id"] != analyst["decision_id"] or
                review["snapshot_id"] != snapshot["snapshot_id"] or review["status"] != "approved" or
                review["final_status"] != "approved" or review["python_validation"]["valid"] is not True or
                review["python_validation"]["errors"] or response.verdict != "APPROVE" or
                response.snapshot_id != snapshot["snapshot_id"] or response.decision_id != analyst["decision_id"] or
                response.action != proposal.action or response.quantity != proposal.quantity):
            raise BotExecutionRejected("Independent review and Python checks do not approve this exact proposal")
        vision_id = step.get("vision_id")
        if not vision_id or review.get("vision_id") != vision_id:
            raise BotExecutionRejected("Automatic execution requires the reviewed frozen chart capture")
        visual = self._row(connection, "ai_vision_analyses", vision_id, "analysis_id")
        if visual is None or visual["image_png"] is None:
            raise BotExecutionRejected("Automatic chart evidence is missing")
        vision = json.loads(visual["payload_json"])
        answers = vision.get("answers") or {}
        image_digest = hashlib.sha256(bytes(visual["image_png"])).hexdigest()
        if (vision.get("status") != "valid" or vision.get("snapshot_id") != snapshot["snapshot_id"] or
                vision.get("image_sha256") != image_digest or review.get("evidence", {}).get("image_sha256") != image_digest or
                answers.get("action") != proposal.action or answers.get("crossover") != snapshot["sma"]["crossover"] or
                answers.get("evidence") != "sufficient" or review.get("evidence", {}).get("named_answers") != answers):
            raise BotExecutionRejected("Frozen chart evidence conflicts with the approved action or Python signal")
        return snapshot, analyst, review, proposal

    def _fresh(self, snapshot, *, observation=None):
        now = aware_utc(self.clock())
        if now < parse_time(snapshot["created_at"]) or now >= parse_time(snapshot["expires_at"]):
            raise BotExecutionRejected("Bot decision snapshot expired or the backend clock moved backward")
        market_clock = now
        if snapshot["mode"] == "replay":
            market_clock = parse_time(observation["receipt_time_utc"]) if observation else parse_time(snapshot["as_of"])
        if market_clock - parse_time(snapshot["candle_metadata"]["interval_end"]) > MAX_CANDLE_AGE:
            raise BotExecutionRejected("Bot decision candle is stale at the current market clock")

    def _account_matches(self, connection, snapshot, account, *, own_order=None):
        orders = [dict(row) for row in self.paper.repository.orders(connection, account["id"])
                  if own_order is None or row["id"] != own_order]
        if (account["cash_micros"], account["shares"], orders) != (
                snapshot["account"]["cash_micros"], snapshot["account"]["shares"], snapshot["account"]["orders"]):
            raise BotExecutionRejected("Simulated cash, position or other orders changed after the frozen decision")

    def enqueue(self, connection, step, analyst, review, snapshot, run):
        """Authorize and submit inside the caller's BEGIN IMMEDIATE transaction."""
        if self.verification_guard is not None and self.verification_guard.enabled:
            raise BotExecutionRejected("Paper automation remains stopped during live-provider verification")
        step = self._row(connection, "bot_steps", step["id"])
        if step is None:
            raise BotExecutionRejected("Bot step no longer exists")
        existing = connection.execute("SELECT order_id FROM bot_order_links WHERE step_id=?", (step["id"],)).fetchone()
        if existing:
            return self._row(connection, "paper_orders", existing["order_id"])
        stored_run = self._row(connection, "bot_runs", step["run_id"])
        if (stored_run is None or stored_run["state"] != "running" or stored_run["generation"] != run["generation"] or
                stored_run["id"] != run["id"] or step["state"] != "analyzing"):
            raise BotExecutionRejected("Automation is stopped or this analysis belongs to an obsolete run")
        snapshot, analyst, review, proposal = self._load(connection, step)
        if (stored_run["account_id"] != snapshot["account_id"] or step["account_id"] != snapshot["account_id"] or
                stored_run["symbol"] != snapshot["symbol"] or stored_run["timeframe"] != snapshot["timeframe"] or
                step["candle_timestamp"] != snapshot["candle"]["timestamp"]):
            raise BotExecutionRejected("Bot run, candle and frozen account context do not match")
        config = json.loads(stored_run["config_json"])
        expected = (config["buy_quantity"] if proposal.action == "BUY" else
                    snapshot["account"]["shares"] if config["sell_all"] else config["sell_quantity"])
        if proposal.quantity != expected:
            raise BotExecutionRejected("Approved quantity differs from the started bot configuration")
        self._fresh(snapshot)
        account = self.paper.account(connection, snapshot["account_id"])
        self._account_matches(connection, snapshot, account)
        if snapshot["mode"] == "replay" and account["cursor"] != snapshot["account_state"]["cursor"]:
            raise BotExecutionRejected("Paper replay advanced before order submission")
        if list(self.paper.repository.pending(connection, snapshot["account_id"])):
            raise BotExecutionRejected("An existing pending paper order prevents safe bot submission")
        request_id = uuid5(NAMESPACE_URL, "trading-dashboard:bot-order:" + step["id"])
        if self.paper.repository.order_for_request(connection, snapshot["account_id"], str(request_id)):
            raise BotExecutionRejected("Automation request identity already belongs to an existing order")
        queued_sequence = (account["cursor"] if snapshot["mode"] == "replay" else
                           connection.execute("SELECT COALESCE(MAX(arrival_sequence),0) FROM observation_arrivals").fetchone()[0])
        request = PaperOrderRequest(request_id=request_id, side=proposal.action.lower(), quantity=proposal.quantity)
        self.paper.submit_in_transaction(connection, snapshot["account_id"], request)
        order = dict(self.paper.repository.order_for_request(connection, snapshot["account_id"], str(request_id)))
        if order["status"] != "pending":
            raise RuntimeError("Validated bot submission did not produce a pending simulated order")
        now = iso_utc(self.clock())
        connection.execute(
            "INSERT INTO bot_order_links(order_id,step_id,run_id,generation,snapshot_id,decision_id,review_id,created_at,queued_sequence) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (order["id"], step["id"], stored_run["id"], stored_run["generation"], snapshot["snapshot_id"],
             analyst["decision_id"], review["review_id"], now, queued_sequence))
        self.repository.update_step(connection, step["id"], state="order_pending", order_id=order["id"],
                                    queued_sequence=queued_sequence, action=proposal.action,
                                    account_state_json=canonical_json(self.paper._snapshot(connection, snapshot["account_id"])),
                                    updated_at=now, reason="Approved simulated order is waiting for a later eligible observation")
        self.repository.event(connection, stored_run["id"], step["id"], "order_pending", now,
                              {"order_id": order["id"], "decision_id": analyst["decision_id"], "review_id": review["review_id"],
                               "queued_sequence": queued_sequence, "action": proposal.action, "quantity": proposal.quantity})
        return order

    def guard(self, connection, order, account, observation, price_micros, executed_at):
        observation = dict(observation)
        link = self._row(connection, "bot_order_links", order["id"], "order_id")
        if link is None:
            return None  # Manual paper orders preserve their existing behavior.
        if self.verification_guard is not None and self.verification_guard.enabled:
            return "Paper automation remains stopped during live-provider verification"
        try:
            run = self._row(connection, "bot_runs", link["run_id"])
            step = self._row(connection, "bot_steps", link["step_id"])
            if (run is None or step is None or run["state"] != "running" or run["generation"] != link["generation"] or
                    step["state"] != "order_pending" or step["order_id"] != order["id"]):
                raise BotExecutionRejected("Automation stopped, restarted or already handled this order")
            snapshot, analyst, review, proposal = self._load(connection, step)
            if (account["id"] != snapshot["account_id"] or run["account_id"] != account["id"] or
                    link["snapshot_id"] != snapshot["snapshot_id"] or link["decision_id"] != analyst["decision_id"] or
                    link["review_id"] != review["review_id"] or order["side"] != proposal.action.lower() or
                    order["quantity"] != proposal.quantity):
                raise BotExecutionRejected("Queued order does not match its approved decision and account")
            self._fresh(snapshot, observation=observation)
            self._account_matches(connection, snapshot, account, own_order=order["id"])
            if snapshot["mode"] != "replay" and (
                    parse_time(observation["receipt_time_utc"]) > aware_utc(self.clock()) or
                    parse_time(observation["source_time_utc"]) > aware_utc(self.clock())):
                return False
            if (observation["source"] != SOURCE or observation["symbol"] != snapshot["symbol"] or
                    observation["disposition"] != "inserted" or observation["arrival_sequence"] <= link["queued_sequence"] or
                    parse_time(observation["receipt_time_utc"]) < parse_time(snapshot["as_of"]) or
                    (snapshot["mode"] != "replay" and parse_time(observation["receipt_time_utc"]) == parse_time(snapshot["as_of"])) or
                    parse_time(observation["source_time_utc"]) < parse_time(snapshot["candle_metadata"]["interval_end"])):
                return False
            return None
        except (BotExecutionRejected, KeyError, ValueError, TypeError, OverflowError) as error:
            return str(error) if isinstance(error, BotExecutionRejected) else "Queued bot evidence failed execution validation"

    def outcome(self, connection, order, observation, *, status, reason=None):
        observation = dict(observation)
        link = self._row(connection, "bot_order_links", order["id"], "order_id")
        if link is None:
            return
        now = iso_utc(self.clock())
        state = "filled" if status == "filled" else "skipped"
        account = self.paper.account(connection, order["account_id"])
        market_clock = self.paper._market_clock(connection, account)
        if observation.get("receipt_time_utc"):
            market_clock = max(market_clock, parse_time(observation["receipt_time_utc"]))
        snapshot = {"account_id": order["account_id"], "cash_micros": account["cash_micros"], "shares": account["shares"],
                    "orders": [dict(row) for row in self.paper.repository.orders(connection, order["account_id"])],
                    "pnl": self.paper.pnl.snapshot(connection, account, market_clock)}
        self.repository.update_step(connection, link["step_id"], state=state, updated_at=now,
                                    reason=reason or "Simulated full fill at a later eligible observed price",
                                    account_state_json=canonical_json(snapshot))
        self.repository.event(connection, link["run_id"], link["step_id"], state, now,
                              {"order_id": order["id"], "decision_id": link["decision_id"], "review_id": link["review_id"],
                               "arrival_sequence": observation["arrival_sequence"], "reason": reason,
                               "account": snapshot})

    def cancel_run(self, connection, run, reason):
        rows = connection.execute(
            "SELECT p.* FROM paper_orders p JOIN bot_order_links b ON b.order_id=p.id WHERE b.run_id=? AND p.status='pending'",
            (run["id"],)).fetchall()
        for row in rows:
            self.paper.repository.reject(connection, row["id"], reason)
            self.outcome(connection, row, {"arrival_sequence": None}, status="rejected", reason=reason)
        return len(rows)

    def expire_pending(self, connection, run):
        """Fail stale bot orders closed even when the feed supplies no new quote."""
        rows = connection.execute(
            "SELECT p.*,b.snapshot_id FROM paper_orders p JOIN bot_order_links b ON b.order_id=p.id "
            "WHERE b.run_id=? AND p.status='pending'", (run["id"],)).fetchall()
        count = 0
        for order in rows:
            snapshot = DecisionRepository.get_snapshot_on(connection, order["snapshot_id"])
            try:
                if snapshot is None:
                    raise BotExecutionRejected("Pending bot snapshot is unavailable")
                account = self.paper.account(connection, order["account_id"])
                market_clock = self.paper._market_clock(connection, account)
                self._fresh(snapshot, observation={"receipt_time_utc": market_clock.isoformat()})
            except BotExecutionRejected as error:
                self.paper.repository.reject(connection, order["id"], str(error))
                self.outcome(connection, order, {"arrival_sequence": None}, status="rejected", reason=str(error))
                count += 1
        return count
