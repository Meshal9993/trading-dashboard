"""Independent proposal review with final authority in Python, never execution."""
import asyncio
import base64
import copy
import hashlib
import math
from uuid import uuid4

from pydantic import ValidationError

from backend.app.db.decisions import canonical_json
from backend.app.db.raw_observations import SOURCE
from backend.app.schemas.decision import ProviderDecision
from backend.app.schemas.review import ReviewerReply
from backend.app.services.decision_provider import ProviderTimeout, ProviderUnavailable, ProviderInvalidOutput
from backend.app.services.decisions import DecisionService, SNAPSHOT_LIFETIME
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.png_evidence import ImageInvalid, validate_png
from backend.app.services.sma import with_sma


class ReviewFailure(Exception):
    def __init__(self, record, http_status):
        self.record, self.http_status = record, http_status


class ReviewService:
    def __init__(self, repository, decisions_service, interactions_repository, provider, clock):
        self.repository, self.decisions, self.interactions = repository, decisions_service, interactions_repository
        self.provider, self.clock = provider, clock

    @staticmethod
    def _pending(claim):
        return {key: claim.get(key) for key in ("review_id", "decision_id", "snapshot_id", "vision_id", "created_at")} | {
            "status": "in_progress", "explanation": "This decision already has a review in progress; retry the same request",
            "read_only": True, "execution_eligible": False,
        }

    def get_review(self, review_id):
        final = self.repository.get_review(review_id)
        claim = None if final else self.repository.get_claim(review_id=review_id)
        return final or (self._pending(claim) if claim else None)

    def get_for_decision(self, decision_id):
        final = self.repository.get_for_decision(decision_id)
        claim = None if final else self.repository.get_claim(decision_id=decision_id)
        return final or (self._pending(claim) if claim else None)

    def _base(self, analyst, vision_id):
        return {
            "review_id": str(uuid4()), "decision_id": analyst["decision_id"],
            "snapshot_id": analyst.get("snapshot_id"), "vision_id": vision_id,
            "created_at": aware_utc(self.clock()).isoformat(), "completed_at": None,
            "analyst": copy.deepcopy(analyst),
            "reviewer": {"provider": self.provider.name, "model": self.provider.model, "response": None,
                         "explanation": "Reviewer has not returned a response", "called": False},
            "python_validation": {"valid": False, "errors": [], "checked_at": None},
            "status": "in_progress", "final_status": "rejected", "http_status": 201,
            "read_only": True, "execution_eligible": False,
            "context_label": "Recorded review only; approval does not authorize execution or remain current indefinitely",
        }

    @staticmethod
    def _return(record):
        if record.get("http_status", 201) >= 400:
            raise ReviewFailure(record, record["http_status"])
        return record

    def _finish(self, record, status, errors, *, http_status=201):
        now = aware_utc(self.clock()).isoformat()
        record.update(status=status, final_status="approved" if status == "approved" else "rejected",
                      completed_at=now, http_status=http_status)
        record["python_validation"] = {"valid": not errors, "errors": list(dict.fromkeys(errors)), "checked_at": now}
        record["rejection_reasons"] = list(dict.fromkeys(errors))
        reply = record["reviewer"].get("response")
        if reply and reply["verdict"] == "REJECT":
            record["rejection_reasons"].append("Independent reviewer veto: " + reply["reason_code"])
        record["explanation"] = ("Independent reviewer and Python checks accepted the saved proposal; Stage 3 is read-only"
                                 if status == "approved" else "The review does not approve this proposal for any execution")
        return self.repository.finish(record)

    def recover_incomplete(self):
        """One-worker startup fails closed; an interrupted provider call is never repeated."""
        recovered = []
        for claim in self.repository.incomplete():
            claim["reviewer"]["called"] = None  # A crashed process cannot prove whether the provider received its call.
            claim["reviewer"]["explanation"] = "Review was interrupted before a final result; create a new analyst decision for another attempt"
            recovered.append(self._finish(claim, "interrupted", ["Review interrupted by backend restart"], http_status=409))
        return recovered

    @staticmethod
    def _snapshot_errors(snapshot):
        errors = []
        if not isinstance(snapshot, dict):
            return ["The analyst has no saved immutable snapshot"]
        try:
            payload = {key: value for key, value in snapshot.items() if key != "snapshot_id"}
            expected_id = "ds_" + hashlib.sha256(canonical_json(payload).encode()).hexdigest()
            if snapshot["snapshot_id"] != expected_id:
                errors.append("Frozen snapshot digest does not match its stored evidence")
            if snapshot["symbol"] != "AAPL" or snapshot["source"] != SOURCE or snapshot["dataset"] != "raw":
                errors.append("Snapshot symbol or market source is unsupported")
            if snapshot["timeframe"] not in ("1m", "5m", "15m", "1h", "1d"):
                errors.append("Snapshot timeframe is unsupported")
            created, expiry = parse_time(snapshot["created_at"]), parse_time(snapshot["expires_at"])
            parse_time(snapshot["as_of"])
            if expiry - created != SNAPSHOT_LIFETIME or snapshot["mode"] not in ("recorded_market_snapshot", "replay"):
                errors.append("Snapshot clocks or account mode are invalid")
            account = snapshot["account"]
            if (any(type(account[key]) is not int or not 0 <= account[key] <= (1 << 63) - 1
                    for key in ("cash_micros", "shares")) or not isinstance(account["orders"], list) or
                    type(snapshot["account_state"]["cursor"]) is not int):
                errors.append("Frozen account cash, position or ledger is invalid")
            if (snapshot["account_state"]["id"] != snapshot["account_id"] or any(
                    snapshot["account_state"][key] != account[key] for key in ("cash_micros", "shares"))):
                errors.append("Frozen account row conflicts with its displayed balances")
            short, long = snapshot["sma"]["short_period"], snapshot["sma"]["long_period"]
            if (type(short) is not int or type(long) is not int or not 1 <= short < long <= 2000 or
                    type(snapshot["order_quantity"]) is not int or not 1 <= snapshot["order_quantity"] <= 1_000_000):
                return errors + ["Snapshot periods or configured quantity are invalid"]
            candles, metadata = snapshot["candles"], snapshot["metadata"]
            if not candles or len(candles) != len(metadata) or len(candles) < long:
                return errors + ["Snapshot completed candle or SMA history is incomplete"]
            previous = None
            for candle, state in zip(candles, metadata):
                time = parse_time(candle["timestamp"])
                if (previous is not None and time <= previous) or state["timestamp"] != candle["timestamp"]:
                    errors.append("Snapshot candle ordering or metadata is invalid")
                if (state["is_complete"] is not True or parse_time(state["interval_end"]) > parse_time(snapshot["as_of"]) or
                        parse_time(state["interval_end"]) <= time):
                    errors.append("Snapshot contains forming or future candles")
                values = [candle[key] for key in ("open", "high", "low", "close")]
                if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in values):
                    errors.append("Snapshot has an invalid candle price")
                elif not candle["low"] <= min(candle["open"], candle["close"]) <= max(candle["open"], candle["close"]) <= candle["high"]:
                    errors.append("Snapshot candle OHLC range is invalid")
                previous = time
            if any(state.get("is_coverage_complete") is not True for state in metadata[-long:]):
                errors.append("Snapshot SMA window has incomplete interval coverage")
            if snapshot["candle"] != candles[-1] or snapshot["candle_metadata"] != metadata[-1]:
                errors.append("Selected candle does not match frozen history")
            calculated = with_sma({"candles": candles, "metadata": metadata}, (short, long))["sma"]["points"]
            point = calculated[-1]
            if (calculated != snapshot["sma_points"] or any(snapshot["sma"][key] != point[key]
                                                          for key in ("short", "long", "crossover")) or
                    point["short"] is None or point["long"] is None):
                errors.append("Frozen SMA or crossover conflicts with recalculated Python values")
            if not snapshot.get("observations"):
                errors.append("Snapshot has no supporting saved market observations")
            else:
                for observation in snapshot["observations"]:
                    if (observation["source"] != SOURCE or observation["symbol"] != "AAPL" or
                            type(observation["arrival_sequence"]) is not int or
                            not 0 < observation["arrival_sequence"] <= snapshot["arrival_sequence"] or
                            parse_time(observation["receipt_time_utc"]) > parse_time(snapshot["as_of"]) or
                            parse_time(observation["source_time_utc"]) >= parse_time(snapshot["candle_metadata"]["interval_end"])):
                        errors.append("Supporting market observation is outside the frozen receipt/candle boundary")
            if snapshot["account"]["account_id"] != snapshot["account_id"]:
                errors.append("Snapshot account identity is inconsistent")
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            errors.append("Frozen snapshot evidence is malformed")
        return list(dict.fromkeys(errors))

    def _validation(self, analyst, snapshot):
        snapshot_errors = self._snapshot_errors(snapshot)
        errors = list(snapshot_errors)
        if analyst["status"] != "valid":
            errors.append("Analyst proposal failed its original Python validation: " + analyst["status"])
        try:
            proposal = ProviderDecision(action=analyst["action"], quantity=analyst["quantity"],
                                        explanation=analyst["provider_explanation"])
        except (ValidationError, ValueError):
            return errors + ["Analyst proposal is not a strict BUY, SELL or HOLD decision"], None
        try:
            raw_proposal = ProviderDecision.model_validate(analyst.get("provider_output"))
            if raw_proposal != proposal:
                errors.append("Saved analyst output contradicts its recorded proposal")
        except (ValidationError, ValueError):
            errors.append("Saved analyst output does not satisfy the strict proposal schema")
        if snapshot and analyst.get("evidence_reference") != "/api/decision-snapshots/" + snapshot["snapshot_id"]:
            errors.append("Analyst evidence reference does not identify its frozen snapshot")
        if snapshot and not snapshot_errors:
            errors.extend(DecisionService._validate_proposal(proposal, snapshot))
            reason = self.decisions._stale_reason(snapshot)
            if reason:
                errors.append(reason)
        return list(dict.fromkeys(errors)), proposal

    def _evidence(self, request, snapshot, analyst):
        evidence = {"vision": None, "image_data_url": None}
        if request.vision_id is None:
            return evidence, []
        vision = self.interactions.get_vision(request.vision_id)
        if vision is None:
            return evidence, ["Selected vision analysis does not exist"]
        if not isinstance(vision, dict) or snapshot is None or vision.get("snapshot_id") != snapshot["snapshot_id"]:
            return evidence, ["Selected vision analysis belongs to a different snapshot"]
        evidence["vision"] = vision
        if (vision.get("status") != "valid" or not isinstance(vision.get("answers"), dict) or
                vision["answers"].get("evidence") != "sufficient" or
                vision["answers"].get("action") != analyst.get("action") or
                vision["answers"].get("crossover") != (snapshot["sma"]["crossover"] or "none")):
            return evidence, ["Selected vision evidence is invalid or contradicts the analyst/Python signal"]
        image = self.interactions.image(request.vision_id)
        if image is None or hashlib.sha256(image).hexdigest() != vision.get("image_sha256"):
            return evidence, ["Saved chart PNG is missing or its digest does not match"]
        data_url = "data:image/png;base64," + base64.b64encode(image).decode()
        try:
            _, metadata, _ = validate_png(data_url)
        except ImageInvalid:
            return evidence, ["Saved chart PNG cannot be validated"]
        expected = {"snapshot_id": snapshot["snapshot_id"], "symbol": snapshot["symbol"], "timeframe": snapshot["timeframe"],
                    "as_of": snapshot["as_of"], "candle_timestamp": snapshot["candle"]["timestamp"]}
        if any(metadata.get(key) != value for key, value in expected.items()):
            return evidence, ["Saved chart PNG metadata conflicts with the frozen snapshot"]
        evidence["image_data_url"] = data_url
        return evidence, []

    def _current_account(self, snapshot):
        if snapshot is None:
            return None
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN")
            account = self.decisions.paper.repository.account(connection, snapshot["account_id"])
            if account is None:
                return None
            return dict(self.decisions.paper._snapshot(connection, snapshot["account_id"]), cursor=account["cursor"])

    async def review(self, request):
        analyst = await asyncio.to_thread(self.decisions.repository.get_decision, request.decision_id)
        if analyst is None:
            raise ReviewFailure({"status": "missing_decision", "decision_id": request.decision_id,
                                 "explanation": "Analyst decision does not exist", "read_only": True,
                                 "execution_eligible": False}, 404)
        owned, record, final = await asyncio.to_thread(self.repository.claim, self._base(analyst, request.vision_id))
        if not owned:
            if record["vision_id"] != request.vision_id:
                raise ReviewFailure(dict(self._pending(record), status="conflict",
                                         explanation="This decision was already reviewed with different evidence; use its original request"), 409)
            if final:
                return self._return(final)
            raise ReviewFailure(self._pending(record), 409)
        snapshot = await asyncio.to_thread(self.decisions.get_snapshot, analyst.get("snapshot_id")) if analyst.get("snapshot_id") else None
        errors, proposal = await asyncio.to_thread(self._validation, analyst, snapshot)
        if snapshot is None or proposal is None or self._snapshot_errors(snapshot):
            record["reviewer"]["explanation"] = "Reviewer was not called because the supplied evidence is incomplete or invalid"
            return self._return(await asyncio.to_thread(self._finish, record, "rejected", errors))
        evidence, evidence_errors = await asyncio.to_thread(self._evidence, request, snapshot, analyst)
        errors.extend(evidence_errors)
        if evidence_errors:
            record["reviewer"]["explanation"] = "Reviewer was not called because the supplied evidence is incomplete or invalid"
            return self._return(await asyncio.to_thread(self._finish, record, "rejected", errors))
        # A well-formed unsafe analyst proposal is still shown to the independent
        # reviewer. Python retains its errors even if that reviewer approves it.
        context = {"snapshot": snapshot, "analyst": copy.deepcopy(analyst), "evidence": evidence,
                   "review_clock": record["created_at"], "current_account": await asyncio.to_thread(self._current_account, snapshot)}
        record["evidence"] = {"vision_id": request.vision_id,
                              "image_sha256": evidence["vision"].get("image_sha256") if evidence["vision"] else None,
                              "named_answers": evidence["vision"].get("answers") if evidence["vision"] else None}
        record["review_context_sha256"] = hashlib.sha256(canonical_json(context).encode()).hexdigest()
        record["reviewer"]["called"] = True
        try:
            timeout = min(30.0, max(0.05, float(getattr(self.provider, "timeout_seconds", 5))))
            raw = await asyncio.wait_for(self.provider.review(copy.deepcopy(context)), timeout=timeout)
        except (asyncio.TimeoutError, ProviderTimeout):
            record["reviewer"]["explanation"] = "Independent reviewer timed out"
            return self._return(await asyncio.to_thread(self._finish, record, "provider_timeout", errors + ["Reviewer timed out"], http_status=504))
        except ProviderInvalidOutput:
            record["reviewer"]["explanation"] = "Independent reviewer returned an invalid named verdict"
            return self._return(await asyncio.to_thread(self._finish, record, "invalid_output", errors + ["Reviewer response is malformed or refused"], http_status=422))
        except Exception:
            record["reviewer"]["explanation"] = "Independent reviewer is unavailable or disabled"
            return self._return(await asyncio.to_thread(self._finish, record, "provider_unavailable", errors + ["Reviewer is unavailable or disabled"], http_status=503))
        record["reviewer"]["provider_output"] = DecisionService._safe_output(raw)
        try:
            reply = ReviewerReply.model_validate(raw)
            if (reply.snapshot_id != snapshot["snapshot_id"] or reply.decision_id != analyst["decision_id"] or
                    reply.action != proposal.action or reply.quantity != proposal.quantity):
                raise ValueError("Reviewer changed the proposal identity or quantity")
        except (ValidationError, ValueError):
            record["reviewer"]["explanation"] = "Reviewer response failed the strict identity/verdict schema"
            return self._return(await asyncio.to_thread(self._finish, record, "invalid_output", errors + ["Reviewer response is malformed or contradictory"], http_status=422))
        record["reviewer"].update(response=reply.model_dump(), explanation=reply.explanation)
        current_errors, _ = await asyncio.to_thread(self._validation, analyst, snapshot)
        errors.extend(current_errors)
        status = "approved" if not errors and reply.verdict == "APPROVE" else "rejected"
        return self._return(await asyncio.to_thread(self._finish, record, status, errors))
