"""Read-only chart interpretation and Python-grounded saved-context answers."""
import asyncio
import copy
import hashlib
from decimal import Decimal
from uuid import uuid4

from pydantic import ValidationError

from backend.app.schemas.ai_interaction import ChatReply, VisionReply
from backend.app.services.decision_provider import ProviderTimeout, ProviderUnavailable, ProviderInvalidOutput
from backend.app.services.decisions import DecisionService
from backend.app.services.interaction_providers import interaction_provider, question_topic
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.png_evidence import ImageInvalid, validate_png


class InteractionFailure(Exception):
    def __init__(self, record, http_status):
        self.record, self.http_status = record, http_status


class InteractionService:
    def __init__(self, repository, decisions_repository, clock, text_provider=None, vision_provider=None):
        self.repository, self.decisions, self.clock = repository, decisions_repository, clock
        self.text_provider = text_provider if text_provider is not None else interaction_provider("text")
        self.vision_provider = vision_provider if vision_provider is not None else interaction_provider("vision")

    def get_vision(self, analysis_id):
        return self.repository.get_vision(analysis_id)

    def get_chat(self, message_id):
        return self.repository.get_chat(message_id)

    def image(self, analysis_id):
        return self.repository.image(analysis_id)

    def _base(self, kind, snapshot, requested_id):
        provider = self.vision_provider if kind == "vision" else self.text_provider
        identifier = str(uuid4())
        return {
            "analysis_id" if kind == "vision" else "message_id": identifier,
            "snapshot_id": snapshot["snapshot_id"] if snapshot else None,
            "requested_snapshot_id": requested_id,
            "created_at": aware_utc(self.clock()).isoformat(),
            "provider": provider.name, "model": provider.model,
            "read_only": True, "execution_eligible": False,
            "status": "valid", "validation_errors": [], "interpretation": None,
            "verified_facts": self.facts(snapshot) if snapshot else {},
            "context_label": "Saved immutable evidence; not a current quote or execution authorization",
        }

    def _save(self, kind, record, image=None):
        return self.repository.save_vision(record, image) if kind == "vision" else self.repository.save_chat(record)

    async def _fail(self, kind, record, status, message, http_status, image=None):
        record.update(status=status, explanation=message, validation_errors=[message])
        saved = await asyncio.to_thread(self._save, kind, record, image)
        raise InteractionFailure(saved, http_status)

    @staticmethod
    def facts(snapshot):
        if snapshot is None:
            return {}
        return {
            "snapshot": {"snapshot_id": snapshot["snapshot_id"], "symbol": snapshot["symbol"],
                         "timeframe": snapshot["timeframe"], "as_of": snapshot["as_of"],
                         "candle_time": snapshot["candle"]["timestamp"], "close": snapshot["candle"]["close"],
                         "source": snapshot["source"], "arrival_sequence": snapshot["arrival_sequence"]},
            "sma": copy.deepcopy(snapshot["sma"]),
            "observations": {"count": len(snapshot["observations"]),
                             "records": copy.deepcopy(snapshot["observations"][-5:])},
            "account": {"account_id": snapshot["account_id"], "cash_micros": snapshot["account"]["cash_micros"],
                        "shares": snapshot["account"]["shares"]},
            "trades": copy.deepcopy(snapshot["account"]["orders"]),
            "pnl": copy.deepcopy(snapshot["account"]["pnl"]),
        }

    @staticmethod
    async def _call(provider, method, *args):
        timeout = min(30.0, max(0.05, float(getattr(provider, "timeout_seconds", 5))))
        return await asyncio.wait_for(getattr(provider, method)(*copy.deepcopy(args)), timeout=timeout)

    async def analyze(self, request):
        snapshot = await asyncio.to_thread(self.decisions.get_snapshot, request.snapshot_id)
        record = self._base("vision", snapshot, request.snapshot_id)
        record.update(answers=None, image_sha256=None, image_url=None)
        if snapshot is None:
            await self._fail("vision", record, "missing_snapshot", "Snapshot does not exist", 404)
        record["snapshot_expired_for_decision"] = aware_utc(self.clock()) >= parse_time(snapshot["expires_at"])
        try:
            image, metadata, dimensions = validate_png(request.image_data_url)
        except ImageInvalid as error:
            await self._fail("vision", record, "invalid_image", str(error), error.http_status)
        expected = {"snapshot_id": snapshot["snapshot_id"], "symbol": snapshot["symbol"],
                    "timeframe": snapshot["timeframe"], "as_of": snapshot["as_of"],
                    "candle_timestamp": snapshot["candle"]["timestamp"]}
        if any(metadata.get(key) != value for key, value in expected.items()):
            await self._fail("vision", record, "snapshot_mismatch", "Chart metadata does not match the frozen snapshot; recapture it", 422)
        record.update(image_sha256=hashlib.sha256(image).hexdigest(), image_dimensions=dimensions,
                      image_url="/api/vision/" + record["analysis_id"] + "/image",
                      capture_metadata=metadata,
                      image_provenance="Metadata matches frozen context; client-supplied pixels are not cryptographically attested")
        try:
            raw = await self._call(self.vision_provider, "analyze", snapshot, request.image_data_url)
        except (asyncio.TimeoutError, ProviderTimeout):
            await self._fail("vision", record, "provider_timeout", "Vision provider timed out", 504, image)
        except ProviderInvalidOutput:
            await self._fail("vision", record, "invalid_output", "Vision provider returned invalid named answers", 422, image)
        except (ProviderUnavailable, Exception):
            await self._fail("vision", record, "provider_unavailable", "Vision provider is unavailable or disabled", 503, image)
        record["provider_output"] = DecisionService._safe_output(raw)
        try:
            reply = VisionReply.model_validate(raw)
        except (ValidationError, ValueError):
            await self._fail("vision", record, "invalid_output", "Vision reply failed the strict named-answer schema", 422, image)
        record.update(answers={"action": reply.action, "crossover": reply.crossover, "evidence": reply.evidence},
                      interpretation=reply.interpretation)
        expected_cross = snapshot["sma"]["crossover"] or "none"
        if reply.evidence != "sufficient" or reply.crossover == "unreadable":
            await self._fail("vision", record, "insufficient_evidence", "Vision interpretation reports insufficient or unreadable evidence", 422, image)
        if reply.crossover != expected_cross:
            await self._fail("vision", record, "conflicting_signal", "Vision crossover conflicts with the verified Python signal", 422, image)
        # Reuse Stage 1 account/strategy rules; a visual claim never overrides them.
        from backend.app.schemas.decision import ProviderDecision
        proposal = ProviderDecision(action=reply.action, quantity=0 if reply.action == "HOLD" else snapshot["order_quantity"],
                                    explanation=reply.interpretation)
        errors = DecisionService._validate_proposal(proposal, snapshot)
        if errors:
            await self._fail("vision", record, "invalid_decision", "; ".join(errors), 422, image)
        return await asyncio.to_thread(self._save, "vision", record, image)

    @staticmethod
    def _topic_refs(snapshot, decision, vision):
        result = {topic: topic + ":" + snapshot["snapshot_id"]
                  for topic in ("summary", "observations", "sma", "trades", "pnl")}
        if decision:
            result["decision"] = "decision:" + decision["decision_id"]
        if vision:
            result["vision"] = "vision:" + vision["analysis_id"]
        return result

    @staticmethod
    def _answer(key, facts):
        if key == "insufficient_evidence":
            return "The saved evidence does not establish an answer to this question. This read-only assistant cannot place trades or provide future prices."
        if key == "summary":
            item = facts["snapshot"]
            return f"Saved {item['symbol']} {item['timeframe']} snapshot at {item['as_of']}: completed candle {item['candle_time']} closed at {item['close']}. This is recorded context, not a current quote."
        if key == "sma":
            item = facts["sma"]
            return f"Python calculated short SMA ({item['short_period']}) = {item['short']}, long SMA ({item['long_period']}) = {item['long']}, crossover = {item['crossover'] or 'none'}."
        if key == "observations":
            item = facts["snapshot"]
            last = facts["observations"]["records"][-1] if facts["observations"]["records"] else None
            trace = (f" Last retained receipt: source timestamp {last['source_time_utc']}, backend receipt {last['receipt_time_utc']}."
                     if last else "")
            return f"The snapshot retains {facts['observations']['count']} saved observation receipts through arrival sequence {item['arrival_sequence']}; source {item['source']}. Latest selected completed candle close is {item['close']} at {item['candle_time']}.{trace} Unknown volume stays unknown."
        if key == "trades":
            item = facts["account"]
            filled = sum(row["status"] == "filled" for row in facts["trades"])
            last = facts["trades"][0] if facts["trades"] else None
            trace = (f" Latest recorded order: {last['side']} {last['quantity']} shares, status {last['status']}."
                     if last else "")
            return f"Frozen simulated account {item['account_id']}: cash ${Decimal(item['cash_micros']) / 1_000_000:.6f}, {item['shares']} shares; {len(facts['trades'])} recorded orders, {filled} filled.{trace} No order was placed by this question."
        if key == "pnl":
            item = facts["pnl"]["current"]
            def money(value):
                return "unavailable" if value is None else f"${Decimal(value) / 1_000_000:.6f}"
            return f"Frozen simulated P&L: realized {money(item['realized_micros'])}, unrealized {money(item['unrealized_micros'])}, total {money(item['total_micros'])}; valuation status {item['valuation_status']}."
        item = facts["decision"]
        return f"Saved decision {item['decision_id']}: status {item['status']}, proposal {item['action'] or 'none'}, quantity {item['quantity'] if item['quantity'] is not None else 'none'}. Stage 1 proposals create no orders."

    async def chat(self, request):
        snapshot = await asyncio.to_thread(self.decisions.get_snapshot, request.snapshot_id)
        record = self._base("chat", snapshot, request.snapshot_id)
        record.update(question=request.question, grounded_answer=None, evidence_refs=[], decision_id=request.decision_id,
                      vision_id=request.vision_id)
        if snapshot is None:
            await self._fail("chat", record, "missing_snapshot", "Snapshot does not exist", 404)
        record["snapshot_expired_for_decision"] = aware_utc(self.clock()) >= parse_time(snapshot["expires_at"])
        decision = await asyncio.to_thread(self.decisions.get_decision, request.decision_id) if request.decision_id else None
        vision = await asyncio.to_thread(self.repository.get_vision, request.vision_id) if request.vision_id else None
        for supplied, linked in ((request.decision_id, decision), (request.vision_id, vision)):
            if supplied and linked is None:
                await self._fail("chat", record, "missing_evidence", "Selected decision or vision evidence does not exist", 404)
            if linked and linked["snapshot_id"] != snapshot["snapshot_id"]:
                await self._fail("chat", record, "snapshot_mismatch", "Selected evidence belongs to a different snapshot", 422)
        if decision:
            record["verified_facts"]["decision"] = {key: decision[key] for key in ("decision_id", "status", "action", "quantity", "explanation")}
        if vision:
            record["verified_facts"]["vision"] = {key: vision[key] for key in ("analysis_id", "status", "answers")}
        topic_refs = self._topic_refs(snapshot, decision, vision)
        context = {"snapshot_id": snapshot["snapshot_id"], "verified_facts": record["verified_facts"],
                   "topic_refs": topic_refs, "read_only": True}
        try:
            raw = await self._call(self.text_provider, "answer", context, request.question)
        except (asyncio.TimeoutError, ProviderTimeout):
            await self._fail("chat", record, "provider_timeout", "Text provider timed out", 504)
        except ProviderInvalidOutput:
            await self._fail("chat", record, "invalid_output", "Text provider returned an invalid saved-evidence answer", 422)
        except (ProviderUnavailable, Exception):
            await self._fail("chat", record, "provider_unavailable", "Text provider is unavailable or disabled", 503)
        record["provider_output"] = DecisionService._safe_output(raw)
        try:
            reply = ChatReply.model_validate(raw)
        except (ValidationError, ValueError):
            await self._fail("chat", record, "invalid_output", "Text reply failed the strict grounded-answer schema", 422)
        refs = reply.evidence_refs
        expected_ref = topic_refs.get(reply.answer_key)
        if (reply.answer_key == "insufficient_evidence" and refs) or (
                reply.answer_key != "insufficient_evidence" and (expected_ref is None or refs != [expected_ref])):
            await self._fail("chat", record, "ungrounded_response", "Model references do not match the selected saved evidence topic", 422)
        # Imperative execution requests cannot be reframed by a provider as an
        # authorized action. Python generates a refusal regardless of its reply.
        answer_key = "insufficient_evidence" if question_topic(request.question) == "insufficient_evidence" else reply.answer_key
        record.update(answer_key=answer_key, interpretation=reply.interpretation,
                      evidence_refs=[] if answer_key == "insufficient_evidence" else refs,
                      grounded_answer=self._answer(answer_key, record["verified_facts"]))
        return await asyncio.to_thread(self._save, "chat", record)
