"""Durable quota and conservative cost accounting; this module makes no HTTP calls.

The verified Decisions rate is $0.10 per million input tokens, with free output.
Cache writes can cost $0.125/M. We apply that conservative ceiling to all
input when estimating known usage, retaining cache counts without assuming a
discount. Admission uses the same $0.125/M upper bound. Dollar amounts use integer nanodollars.
A voice reservation holds the entire remaining budget; this local reservation
is not a provider-enforced billing cap. Voice stays globally active until an
independent server-side terminal confirmation, including across a restart.
"""
import json
import math
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from uuid import UUID, uuid4

from backend.app.db.live_verification import LiveVerificationRepository
from backend.app.services.decision_provider import ProviderUnavailable

NANOS_PER_DOLLAR = 1_000_000_000
MAX_INPUT_BOUND = 131_072
MAX_OUTPUT_TOKENS = 256
MAX_NONVOICE_ATTEMPTS = 4
MAX_VOICE_SECONDS = 60
INPUT_RESERVATION_NANOS = 125
INPUT_ESTIMATE_NANOS = 125
_ROLES = {"analyst", "decision", "reviewer", "text", "chat", "vision"}
_TERMINAL = {"succeeded", "failed", "invalid_output", "timeout", "cancelled", "uncertain", "closed", "rejected"}


class LiveVerificationUnavailable(ProviderUnavailable):
    """A safe admission failure, without caller or provider content."""


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _money_nanos(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Live verification cost must be a finite decimal amount")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or (positive and amount == 0) or amount > 1_000_000:
            raise ValueError
        return int((amount * NANOS_PER_DOLLAR).to_integral_value(rounding=ROUND_CEILING))
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError("Live verification cost must be a finite decimal amount") from None


def _usage(raw, input_bound, output_limit):
    """Accept only strict counters; caller content and arbitrary fields are discarded."""
    if not isinstance(raw, dict):
        raise ValueError("Live verification usage is invalid")
    details = raw.get("input_tokens_details", {})
    if not isinstance(details, dict):
        raise ValueError("Live verification usage is invalid")
    cached = raw.get("cached_input_tokens", details.get("cached_tokens", 0))
    incoming, outgoing = raw.get("input_tokens"), raw.get("output_tokens")
    if not (_integer(incoming, 0, input_bound) and _integer(outgoing, 0, output_limit)
            and _integer(cached, 0, incoming)):
        raise ValueError("Live verification usage is invalid")
    if "total_tokens" in raw and (type(raw["total_tokens"]) is not int or raw["total_tokens"] != incoming + outgoing):
        raise ValueError("Live verification usage is invalid")
    return {"input_tokens": incoming, "output_tokens": outgoing, "cached_input_tokens": cached}


def _voice_usage(raw):
    """Store duration counters only, without provider envelopes or content."""
    if not isinstance(raw, dict):
        return {}
    result = {}
    for name in ("seconds", "active_seconds", "paused_seconds"):
        value = raw.get(name)
        if value is None:
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 86400:
            return {}
        result[name] = value
    return result


class LiveVerificationGuard:
    def __init__(self, database, clock=None, enabled=False, run_id=None, budget_usd="1"):
        # A truthy string is not an enable flag. Environment parsing is explicit.
        self.enabled = enabled is True
        self.run_id = None
        self.database = database
        self.repository = LiveVerificationRepository(database)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.budget_nanos = _money_nanos(budget_usd, positive=True)
        if self.budget_nanos > NANOS_PER_DOLLAR:
            raise ValueError("Live verification budget cannot exceed one dollar")
        if self.enabled:
            try:
                if not isinstance(run_id, str):
                    raise ValueError
                self.run_id = str(UUID(run_id))
            except (ValueError, AttributeError):
                raise ValueError("Enabled live verification requires a UUID run ID") from None
        self._initialized = False

    @classmethod
    def from_environment(cls, database, clock=None, environment=None):
        import os
        values = os.environ if environment is None else environment
        return cls(database, clock, enabled=values.get("LIVE_VERIFICATION_ENABLED") == "true",
                   run_id=values.get("LIVE_VERIFICATION_RUN_ID"),
                   budget_usd=values.get("LIVE_VERIFICATION_BUDGET_USD", "1"))

    def _now(self):
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Live verification clock must return a timezone-aware datetime")
        return now.astimezone(timezone.utc)

    def initialize(self):
        if not self.enabled:
            return
        self.repository.initialize()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            original = connection.execute("SELECT * FROM live_verification_runs WHERE run_id=?", (self.run_id,)).fetchone()
            if original is None:
                connection.execute(
                    """INSERT INTO live_verification_runs
                       (run_id,created_at,budget_nanos,max_nonvoice_attempts,max_voice_attempts,max_voice_seconds)
                       VALUES (?,?,?,4,1,60)""", (self.run_id, self._now().isoformat(), self.budget_nanos))
            elif original["budget_nanos"] != self.budget_nanos:
                raise LiveVerificationUnavailable("The saved verification run budget cannot be changed")
        self._initialized = True

    def _ensure(self):
        if not self.enabled:
            raise LiveVerificationUnavailable("Live verification is disabled")
        if not self._initialized:
            self.initialize()

    def recover(self):
        """Release interrupted nonvoice work; preserve unknown cost and voice leases.

        Call once at process startup, before accepting requests. This is not a
        timeout sweeper: a second process must never recover a running worker.
        The deployment retains the project's explicit single-worker assumption.
        """
        if not self.enabled:
            return
        self._ensure()
        now = self._now().isoformat()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute("SELECT * FROM current_live_verification_requests WHERE active=1").fetchall()
            for row in rows:
                if row["status"] == "recovered_uncertain":
                    continue
                self.repository.event_on(connection, row["request_id"], now, "recovered_uncertain",
                                         row["kind"] == "voice", row["reserved_nanos"])

    def reserve(self, role, model, input_bound, output_limit, kind="nonvoice"):
        self._ensure()
        if (kind not in {"nonvoice", "voice"} or not _integer(input_bound, 1, MAX_INPUT_BOUND)
                or not _integer(output_limit, 1, MAX_OUTPUT_TOKENS)
                or (kind == "nonvoice" and (role not in _ROLES or model != "gpt-6-luna"))
                or (kind == "voice" and (role != "voice" or model != "gpt-live-1.1"))):
            raise LiveVerificationUnavailable("Live verification request bounds or model are invalid")
        now = self._now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # Across every role AND every run in this database, reject; never queue.
            if connection.execute("SELECT 1 FROM current_live_verification_requests WHERE active=1 LIMIT 1").fetchone():
                raise LiveVerificationUnavailable("Another live verification request or unconfirmed voice session is active")
            rows = self.repository.requests_on(connection, self.run_id)
            if sum(row["kind"] == kind for row in rows) >= (4 if kind == "nonvoice" else 1):
                raise LiveVerificationUnavailable("The saved verification run attempt allowance is exhausted")
            remaining = self.budget_nanos - sum(row["charged_nanos"] for row in rows)
            reserved = input_bound * INPUT_RESERVATION_NANOS if kind == "nonvoice" else remaining
            if reserved <= 0 or reserved > remaining:
                raise LiveVerificationUnavailable("The saved verification run budget is exhausted")
            request_id = str(uuid4())
            connection.execute(
                """INSERT INTO live_verification_requests
                   (request_id,run_id,created_at,role,model,kind,input_bound,output_limit,reserved_nanos,voice_deadline_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (request_id, self.run_id, now.isoformat(), role, model, kind, input_bound, output_limit,
                 reserved, (now + timedelta(seconds=MAX_VOICE_SECONDS)).isoformat() if kind == "voice" else None))
            self.repository.event_on(connection, request_id, now.isoformat(), "reserved", True, reserved)
        return request_id

    def finish(self, request_id, status, usage=None, cost=None, *, server_confirmed=False):
        """Record only bounded counters/status, never provider bodies or exceptions.

        Invalid/missing usage retains the reserved amount. Nonvoice completion,
        including cancellation/timeout, releases the active slot but consumes an
        attempt. Voice failure never proves remote closure; only independently
        server-confirmed closed/rejected status releases its global lease.
        """
        self._ensure()
        aliases = {"success": "succeeded", "completed": "succeeded", "failure": "failed"}
        status = aliases.get(status, status)
        if status not in _TERMINAL or type(server_confirmed) is not bool:
            raise LiveVerificationUnavailable("Live verification completion status is invalid")
        now = self._now().isoformat()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self.repository.current_on(connection, request_id)
            if row is None or (row["run_id"] != self.run_id
                               and not (row["kind"] == "voice" and server_confirmed and status in {"closed", "rejected"})):
                raise LiveVerificationUnavailable("Live verification request is unavailable")
            if row["kind"] == "nonvoice" and (server_confirmed or cost is not None or status in {"closed", "rejected"}):
                raise LiveVerificationUnavailable("Nonvoice accounting must use verified token counters")
            if row["kind"] == "voice" and status in {"closed", "rejected"} and not server_confirmed:
                raise LiveVerificationUnavailable("Voice closure requires server confirmation")
            if server_confirmed and (row["kind"] != "voice" or status not in {"closed", "rejected"}):
                raise LiveVerificationUnavailable("Voice closure confirmation is invalid")
            normalized = None
            if usage is not None:
                try:
                    normalized = _usage(usage, row["input_bound"], row["output_limit"])
                except ValueError:
                    # Malformed usage is not a refund, even if answers were valid.
                    normalized = None
            voice_usage = _voice_usage(usage) if row["kind"] == "voice" else {}
            active = row["kind"] == "voice" and not server_confirmed
            charged, basis = row["reserved_nanos"], "reservation"
            if row["kind"] == "nonvoice" and normalized is not None:
                charged = normalized["input_tokens"] * INPUT_ESTIMATE_NANOS
                basis = "conservative_decisions_estimate"
            elif row["kind"] == "voice" and cost is not None and server_confirmed:
                charged, basis = _money_nanos(cost), "reported_voice_estimate"
            signature = (status, int(active), int(normalized is not None),
                         normalized["input_tokens"] if normalized else None,
                         normalized["output_tokens"] if normalized else None,
                         normalized["cached_input_tokens"] if normalized else None,
                         json.dumps(voice_usage, sort_keys=True, separators=(",", ":")),
                         charged, basis, int(server_confirmed))
            previous = tuple(row[key] for key in ("status", "active", "usage_known", "input_tokens", "output_tokens",
                                                  "cached_input_tokens", "voice_usage_json", "charged_nanos", "cost_basis", "server_confirmed"))
            if signature == previous:
                return
            # A terminal nonvoice result cannot later be repriced or overwritten.
            if not row["active"]:
                raise LiveVerificationUnavailable("Live verification completion is already recorded")
            self.repository.event_on(connection, request_id, now, status, active, charged,
                                     normalized, basis, server_confirmed, voice_usage)

    def active_requests(self):
        """Global safe leases for the server-side startup/closure monitor."""
        if not self.enabled:
            return []
        self._ensure()
        with self.database.connect() as connection:
            rows = connection.execute("SELECT * FROM current_live_verification_requests WHERE active=1 ORDER BY created_at,request_id").fetchall()
        keys = ("run_id", "request_id", "created_at", "kind", "role", "model", "status", "voice_deadline_at", "reserved_nanos")
        return [{key: row[key] for key in keys} for row in rows]

    def status(self):
        if not self.enabled:
            return {"enabled": False, "run_id": None, "requests": [], "nonvoice_attempts": 0, "voice_attempts": 0,
                    "active": False, "budget_usd": str(Decimal(self.budget_nanos) / NANOS_PER_DOLLAR),
                    "accounted_usd": "0", "remaining_usd": "0"}
        self._ensure()
        with self.database.connect() as connection:
            rows = self.repository.requests_on(connection, self.run_id)
            active = connection.execute("SELECT 1 FROM current_live_verification_requests WHERE active=1 LIMIT 1").fetchone() is not None
        charged = sum(row["charged_nanos"] for row in rows)
        safe_fields = ("request_id", "created_at", "role", "model", "kind", "input_bound", "output_limit",
                       "voice_deadline_at", "status", "active", "usage_known", "input_tokens", "output_tokens",
                       "cached_input_tokens", "voice_usage_json", "reserved_nanos", "charged_nanos", "cost_basis", "server_confirmed")
        return {"enabled": True, "run_id": self.run_id, "budget_usd": str(Decimal(self.budget_nanos) / NANOS_PER_DOLLAR),
                "accounted_usd": str(Decimal(charged) / NANOS_PER_DOLLAR),
                "remaining_usd": str(Decimal(max(0, self.budget_nanos - charged)) / NANOS_PER_DOLLAR),
                "nonvoice_attempts": sum(row["kind"] == "nonvoice" for row in rows),
                "voice_attempts": sum(row["kind"] == "voice" for row in rows), "active": active,
                "requests": [{key: row[key] for key in safe_fields} for row in rows]}

    @asynccontextmanager
    async def nonvoice(self, role, model, input_bound, output_limit):
        """Optional adapter convenience with cancellation-safe unknown accounting."""
        request_id = self.reserve(role, model, input_bound, output_limit)
        reservation = _Reservation(self, request_id)
        try:
            yield reservation
        finally:
            if not reservation.finished:
                self.finish(request_id, "uncertain")


class _Reservation:
    def __init__(self, guard, request_id):
        self.guard, self.request_id, self.finished = guard, request_id, False

    def finish(self, usage=None, status="succeeded"):
        self.guard.finish(self.request_id, status, usage)
        self.finished = True
