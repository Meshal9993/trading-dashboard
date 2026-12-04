"""Frozen evidence and analysis-only proposals. This module cannot submit orders."""
import asyncio
import copy
import hashlib
import json
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from pydantic import ValidationError

from backend.app.db.decisions import canonical_json
from backend.app.db.raw_observations import SOURCE
from backend.app.schemas.decision import ProviderDecision
from backend.app.services.decision_provider import ProviderTimeout, ProviderUnavailable, ProviderInvalidOutput
from backend.app.services.minute_candles import aware_utc, parse_time
from backend.app.services.sma import with_sma

SNAPSHOT_LIFETIME = timedelta(seconds=180)
MAX_CANDLE_AGE = timedelta(seconds=180)
MICROS = 1_000_000
SQLITE_MAX_INT = (1 << 63) - 1


class SnapshotIneligible(ValueError):
    def __init__(self, status, message, http_status=422):
        self.status, self.http_status = status, http_status
        super().__init__(message)


class DecisionFailure(Exception):
    def __init__(self, record, http_status):
        self.record, self.http_status = record, http_status


def public_record(record):
    return dict(record, read_only=True, execution_eligible=False)


class DecisionService:
    def __init__(self, repository, raw_repository, history, paper, provider, clock):
        self.repository, self.raw, self.history = repository, raw_repository, history
        self.paper, self.provider, self.clock = paper, provider, clock

    def _record(self, status, explanation, *, snapshot=None, errors=None, output=None, proposal=None):
        record = {
            "decision_id": str(uuid4()), "snapshot_id": snapshot["snapshot_id"] if snapshot else None,
            "created_at": aware_utc(self.clock()).isoformat(),
            "provider": self.provider.name, "model": self.provider.model, "status": status,
            "action": proposal.action if proposal else None,
            "quantity": proposal.quantity if proposal else None,
            "explanation": explanation,
            "provider_explanation": proposal.explanation if proposal else None,
            "evidence_reference": ("/api/decision-snapshots/" + snapshot["snapshot_id"]) if snapshot else None,
            "validation_errors": errors or [], "provider_output": output,
        }
        return public_record(self.repository.insert_decision(record))

    def _fail(self, status, message, http_status, **kwargs):
        raise DecisionFailure(self._record(status, message, errors=[message], **kwargs), http_status)

    def create_snapshot(self, request):
        try:
            return self._create_snapshot(request)
        except SnapshotIneligible as error:
            self._fail(error.status, str(error), error.http_status)

    def _create_snapshot(self, request):
        created = aware_utc(self.clock())
        with self.repository.database.connect() as connection:
            # One consistent view of observations, account, ledger and saved evidence.
            # Finish this short transaction before awaiting any provider.
            connection.execute("BEGIN IMMEDIATE")
            account = self.paper.repository.account(connection, request.account_id)
            if account is None:
                raise SnapshotIneligible("missing_account", "Simulated account does not exist", 404)
            replay = request.account_id != "live"
            rows = self.raw.arrivals(through_sequence=account["cursor"] if replay else None,
                                     transaction=connection)
            as_of = (max((parse_time(row["receipt_time_utc"]) for row in rows),
                         default=parse_time(account["replay_start"])) if replay else created)
            prefix = []
            for row in rows:
                if parse_time(row["receipt_time_utc"]) > as_of:
                    break
                prefix.append(row)
            try:
                history = self.history.calculate(symbol=request.symbol, timeframe=request.timeframe,
                                                 as_of=as_of, dataset="raw", arrivals=prefix)
            except ValueError:
                raise SnapshotIneligible("missing_market_data", "Recorded market observations cannot form valid candles") from None
            completed = {row["timestamp"]: row for row in history["metadata"] if row["is_complete"]}
            candles = [row for row in history["candles"] if row["timestamp"] in completed]
            if not candles:
                raise SnapshotIneligible("missing_market_data", "No completed AAPL regular-session candle is available")
            history["candles"] = candles
            history["metadata"] = [completed[row["timestamp"]] for row in candles]
            history = with_sma(history, (request.short_period, request.long_period))
            point = history["sma"]["points"][-1]
            if point["short"] is None or point["long"] is None:
                raise SnapshotIneligible("incomplete_snapshot", "Not enough completed candles for both SMA periods")
            window = history["metadata"][-request.long_period:]
            if any(not row["is_coverage_complete"] for row in window):
                raise SnapshotIneligible("incomplete_snapshot", "The SMA window contains partially covered intervals")
            latest = candles[-1]
            interval_end = parse_time(completed[latest["timestamp"]]["interval_end"])
            if as_of - interval_end > MAX_CANDLE_AGE:
                raise SnapshotIneligible("stale_snapshot", "Latest completed candle is older than 180 seconds at the decision clock", 409)
            relevant = [row for row in prefix if row["source"] == SOURCE and row["symbol"] == request.symbol
                        and parse_time(row["source_time_utc"]) < interval_end]
            snapshot = {
                "schema_version": 1, "created_at": created.isoformat(), "as_of": as_of.isoformat(),
                "expires_at": (created + SNAPSHOT_LIFETIME).isoformat(),
                "symbol": request.symbol, "account_id": request.account_id,
                "mode": "replay" if replay else "recorded_market_snapshot",
                "timeframe": request.timeframe, "source": SOURCE, "dataset": "raw",
                "is_guaranteed_realtime": False, "read_only": True,
                "order_quantity": request.order_quantity,
                "arrival_sequence": prefix[-1]["arrival_sequence"] if prefix else 0,
                "candle": latest, "candle_metadata": completed[latest["timestamp"]],
                "sma": {"short_period": request.short_period, "long_period": request.long_period,
                        "short": point["short"], "long": point["long"], "crossover": point["crossover"]},
                "candles": candles, "metadata": history["metadata"], "sma_points": history["sma"]["points"],
                "observations": relevant, "account": self.paper._snapshot(connection, request.account_id),
                "account_state": dict(account),
            }
            snapshot["snapshot_id"] = "ds_" + hashlib.sha256(canonical_json(snapshot).encode()).hexdigest()
            return self.repository.insert_snapshot(connection, snapshot)

    def get_snapshot(self, snapshot_id):
        return self.repository.get_snapshot(snapshot_id)

    def get_decision(self, decision_id):
        record = self.repository.get_decision(decision_id)
        return public_record(record) if record else None

    def _stale_reason(self, snapshot):
        now = aware_utc(self.clock())
        if now < parse_time(snapshot["created_at"]) or now >= parse_time(snapshot["expires_at"]):
            return "Snapshot has expired or the decision clock moved backward; capture a new snapshot"
        if snapshot["mode"] != "replay" and now - parse_time(snapshot["candle_metadata"]["interval_end"]) > MAX_CANDLE_AGE:
            return "Snapshot's completed candle is older than 180 seconds; capture fresh market data"
        with self.repository.database.connect() as connection:
            connection.execute("BEGIN")
            account = self.paper.repository.account(connection, snapshot["account_id"])
            if account is None:
                return "Simulated account is no longer available"
            if snapshot["account_id"] != "live" and account["cursor"] != snapshot["account_state"]["cursor"]:
                return "Replay account advanced; capture a snapshot at its new cursor"
            orders = [dict(row) for row in self.paper.repository.orders(connection, snapshot["account_id"])]
            if (account["cash_micros"], account["shares"], orders) != (
                    snapshot["account"]["cash_micros"], snapshot["account"]["shares"], snapshot["account"]["orders"]):
                return "Simulated cash, position or orders changed; capture a new snapshot"
        return None

    @staticmethod
    def _safe_output(raw):
        try:
            rendered = canonical_json(raw)
            if len(rendered.encode()) <= 16_384:
                return json.loads(rendered)
        except (ValueError, TypeError, OverflowError, RecursionError):
            pass
        return {"unavailable": "Provider output was non-JSON, non-finite or exceeded the audit size limit"}

    @staticmethod
    def _validate_proposal(proposal, snapshot):
        errors = []
        if proposal.action == "HOLD":
            return errors
        if proposal.quantity != snapshot["order_quantity"]:
            errors.append("Model quantity must equal the snapshot's configured whole-share order size")
        account = snapshot["account"]
        price = int((Decimal(str(snapshot["candle"]["close"])) * MICROS).to_integral_value(rounding=ROUND_HALF_UP))
        if not 0 < price <= SQLITE_MAX_INT:
            errors.append("Candle price is outside the simulator's supported range")
        if proposal.action == "BUY":
            if snapshot["sma"]["crossover"] != "up":
                errors.append("BUY requires the recorded upward SMA crossover")
            if price * proposal.quantity > account["cash_micros"]:
                errors.append("Insufficient simulated cash at the snapshot reference price")
            if account["shares"] + proposal.quantity > SQLITE_MAX_INT:
                errors.append("Simulated position limit exceeded")
        else:
            if snapshot["sma"]["crossover"] != "down":
                errors.append("SELL requires the recorded downward SMA crossover")
            if proposal.quantity > account["shares"]:
                errors.append("Insufficient simulated shares")
            if account["cash_micros"] + price * proposal.quantity > SQLITE_MAX_INT:
                errors.append("Simulated cash limit exceeded")
        return errors

    @staticmethod
    def _facts(snapshot, proposal):
        return (f"Provider proposes {proposal.action} ({proposal.quantity} shares). "
                f"Recorded {snapshot['symbol']} {snapshot['timeframe']} candle {snapshot['candle']['timestamp']} "
                f"closed at {snapshot['candle']['close']}; short SMA={snapshot['sma']['short']}, "
                f"long SMA={snapshot['sma']['long']}, crossover={snapshot['sma']['crossover'] or 'none'}. "
                f"Frozen simulated cash={snapshot['account']['cash_micros']} millionths of a dollar, "
                f"shares={snapshot['account']['shares']}. Stage 1 analysis creates no order.")

    async def request(self, snapshot_id):
        snapshot = await asyncio.to_thread(self.get_snapshot, snapshot_id)
        if snapshot is None:
            await asyncio.to_thread(self._fail, "missing_snapshot", "Snapshot does not exist", 404)
        reason = await asyncio.to_thread(self._stale_reason, snapshot)
        if reason:
            await asyncio.to_thread(self._fail, "stale_snapshot", reason, 409, snapshot=snapshot)
        try:
            timeout = min(30.0, max(0.05, float(getattr(self.provider, "timeout_seconds", 5))))
            # Providers receive a disposable copy, never the stored evidence object.
            raw = await asyncio.wait_for(self.provider.decide(copy.deepcopy(snapshot)), timeout=timeout)
        except (asyncio.TimeoutError, ProviderTimeout):
            await asyncio.to_thread(self._fail, "provider_timeout", "Decision provider timed out", 504, snapshot=snapshot)
        except ProviderInvalidOutput:
            await asyncio.to_thread(self._fail, "invalid_output", "Decision provider returned an invalid named answer", 422, snapshot=snapshot)
        except ProviderUnavailable:
            await asyncio.to_thread(self._fail, "provider_unavailable", "Decision provider is unavailable or disabled", 503, snapshot=snapshot)
        except Exception:
            # Do not expose provider exception strings, which can contain credentials.
            await asyncio.to_thread(self._fail, "provider_unavailable", "Decision provider failed", 503, snapshot=snapshot)
        output = self._safe_output(raw)
        try:
            if not isinstance(raw, dict):
                raise ValueError("Provider must return a JSON object")
            proposal = ProviderDecision.model_validate(raw)
        except (ValidationError, ValueError):
            await asyncio.to_thread(self._fail, "invalid_output", "Provider response failed the strict action, quantity or explanation schema",
                                    422, snapshot=snapshot, output=output)
        reason = await asyncio.to_thread(self._stale_reason, snapshot)
        if reason:
            await asyncio.to_thread(self._fail, "stale_snapshot", reason, 409, snapshot=snapshot, output=output)
        errors = self._validate_proposal(proposal, snapshot)
        if errors:
            record = await asyncio.to_thread(self._record, "invalid_decision", self._facts(snapshot, proposal),
                                             snapshot=snapshot, errors=errors, output=output, proposal=proposal)
            raise DecisionFailure(record, 422)
        return await asyncio.to_thread(self._record, "valid", self._facts(snapshot, proposal),
                                       snapshot=snapshot, proposal=proposal, output=output)
