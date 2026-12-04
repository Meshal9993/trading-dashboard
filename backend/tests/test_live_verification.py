"""Offline durable admission tests; only disposable SQLite and synthetic counters."""
import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest

from backend.app.db.database import Database
from backend.app.services.live_verification import LiveVerificationGuard, LiveVerificationUnavailable

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)
RUN = "47a50908-6ac2-487a-bf22-83c5a4f32e1d"


@pytest.fixture
def database(tmp_path):
    result = Database(tmp_path / "disposable-live-verification.sqlite3")
    result.initialize()
    return result


@pytest.fixture
def guard(database):
    result = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=RUN)
    result.initialize()
    return result


def reserve(guard, role="analyst", bound=1000):
    return guard.reserve(role, "gpt-6-luna", bound, 256)


def usage(incoming=80, outgoing=10, cached=0):
    return {"input_tokens": incoming, "output_tokens": outgoing, "cached_input_tokens": cached}


def test_defaults_and_strict_environment_gate_never_touch_database(tmp_path):
    database = Database(tmp_path / "must-not-be-created.sqlite3")
    for value in (None, "false", "TRUE", "True", "true ", "1", "yes"):
        environment = {"LIVE_VERIFICATION_RUN_ID": RUN}
        if value is not None:
            environment["LIVE_VERIFICATION_ENABLED"] = value
        guard = LiveVerificationGuard.from_environment(database, environment=environment)
        guard.initialize()
        guard.recover()
        assert guard.enabled is False
        assert guard.status()["enabled"] is False
        assert guard.active_requests() == []
        with pytest.raises(LiveVerificationUnavailable, match="disabled"):
            reserve(guard)
    assert not database.path.exists()
    assert LiveVerificationGuard(database, enabled="true", run_id=RUN).enabled is False


@pytest.mark.parametrize("run_id", [None, "", "not-a-uuid", 1, True])
def test_explicit_enable_requires_uuid(database, run_id):
    with pytest.raises(ValueError, match="UUID"):
        LiveVerificationGuard(database, enabled=True, run_id=run_id)


def test_enabled_environment_with_uuid_does_not_open_database_until_initialize(tmp_path):
    database = Database(tmp_path / "not-yet-created.sqlite3")
    guard = LiveVerificationGuard.from_environment(database, environment={"LIVE_VERIFICATION_ENABLED": "true", "LIVE_VERIFICATION_RUN_ID": RUN})
    assert guard.enabled is True
    assert guard.run_id == RUN
    assert not database.path.exists()


@pytest.mark.parametrize("amount", [True, 1.0, "NaN", "Infinity", "-1", "0", "1.01"])
def test_budget_is_finite_positive_capped_and_does_not_accept_bool(database, amount):
    with pytest.raises(ValueError):
        LiveVerificationGuard(database, enabled=True, run_id=RUN, budget_usd=amount)


@pytest.mark.parametrize("role,model,bound,limit,kind", [
    ("analyst", "unknown-model", 100, 256, "nonvoice"),
    ("unknown-role", "gpt-6-luna", 100, 256, "nonvoice"),
    ("analyst", "gpt-6-luna", True, 256, "nonvoice"),
    ("analyst", "gpt-6-luna", 0, 256, "nonvoice"),
    ("analyst", "gpt-6-luna", 131073, 256, "nonvoice"),
    ("analyst", "gpt-6-luna", 100, True, "nonvoice"),
    ("analyst", "gpt-6-luna", 100, 257, "nonvoice"),
    ("voice", "gpt-6-luna", 100, 256, "voice"),
    ("voice", "gpt-live-1.1", 100, 256, "nonvoice"),
    ("analyst", "gpt-6-luna", 100, 256, "unknown"),
])
def test_invalid_admission_never_consumes_attempt(guard, role, model, bound, limit, kind):
    with pytest.raises(LiveVerificationUnavailable, match="invalid"):
        guard.reserve(role, model, bound, limit, kind)
    assert guard.status()["nonvoice_attempts"] == 0
    assert guard.status()["voice_attempts"] == 0


def test_attempts_failures_and_unknown_cost_survive_restart(database, guard):
    statuses = ["succeeded", "failed", "timeout", "cancelled"]
    for index, status in enumerate(statuses):
        request_id = reserve(guard, ("analyst", "vision", "reviewer", "text")[index])
        guard.finish(request_id, status, usage=usage() if index == 0 else None)
        guard = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=RUN)
        guard.initialize()
        guard.recover()
    status = guard.status()
    assert status["nonvoice_attempts"] == 4
    assert status["active"] is False
    assert Decimal(status["accounted_usd"]) == Decimal("0.000385")
    assert [r["status"] for r in status["requests"]].count("succeeded") == 1
    with pytest.raises(LiveVerificationUnavailable, match="allowance"):
        reserve(guard)
    assert guard.status()["nonvoice_attempts"] == 4


def test_global_concurrency_is_atomic_across_guards_roles_and_run_ids(database, guard):
    other = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=str(uuid4()))
    other.initialize()
    barrier = Barrier(2)

    def attempt(current, role):
        barrier.wait()
        try:
            return reserve(current, role)
        except LiveVerificationUnavailable:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt, guard, "analyst")
        second = pool.submit(attempt, other, "reviewer")
        results = [first.result(), second.result()]
    assert sum(value is not None for value in results) == 1
    assert len(guard.active_requests()) == len(other.active_requests()) == 1
    active = guard.active_requests()[0]
    owner = guard if active["run_id"] == guard.run_id else other
    owner.finish(active["request_id"], "failed")
    assert guard.active_requests() == []
    reserve(other, "vision")


def test_known_usage_is_conservative_with_cache_counts_and_free_output(guard):
    request_id = reserve(guard)
    guard.finish(request_id, "succeeded", usage={"input_tokens": 100, "output_tokens": 256,
                                               "total_tokens": 356, "input_tokens_details": {"cached_tokens": 80}})
    item = guard.status()["requests"][0]
    assert item["cached_input_tokens"] == 80
    assert item["charged_nanos"] == 100 * 125
    assert item["reserved_nanos"] == 1000 * 125
    assert item["cost_basis"] == "conservative_decisions_estimate"
    assert item["usage_known"] == 1


@pytest.mark.parametrize("bad", [
    {}, {"input_tokens": True, "output_tokens": 1}, {"input_tokens": -1, "output_tokens": 1},
    {"input_tokens": 10.0, "output_tokens": 1}, {"input_tokens": 10, "output_tokens": False},
    {"input_tokens": 1001, "output_tokens": 1}, {"input_tokens": 10, "output_tokens": 257},
    {"input_tokens": 10, "output_tokens": 1, "cached_input_tokens": 11},
    {"input_tokens": 10, "output_tokens": 1, "total_tokens": 12},
    {"input_tokens": 10, "output_tokens": 1, "input_tokens_details": "raw-secret"},
])
def test_invalid_usage_cannot_refund_reservation(guard, bad):
    request_id = reserve(guard)
    guard.finish(request_id, "invalid_output", usage=bad)
    result = guard.status()["requests"][0]
    assert result["usage_known"] == 0
    assert result["charged_nanos"] == result["reserved_nanos"] == 125000
    assert result["active"] == 0


def test_empty_usage_can_report_true_zero_counters(guard):
    request_id = reserve(guard)
    guard.finish(request_id, "succeeded", usage=usage(0, 0, 0))
    result = guard.status()["requests"][0]
    assert result["usage_known"] == 1
    assert result["charged_nanos"] == 0


def test_admission_reserves_budget_before_work_and_retains_unknown_charges(database):
    guard = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=RUN, budget_usd="0.0002")
    first = reserve(guard)
    with pytest.raises(LiveVerificationUnavailable, match="active"):
        reserve(guard)
    guard.finish(first, "timeout")
    with pytest.raises(LiveVerificationUnavailable, match="budget"):
        reserve(guard)
    assert guard.status()["nonvoice_attempts"] == 1
    assert guard.status()["remaining_usd"] == "0.000075"


def test_same_run_budget_cannot_be_reset_or_increased(database):
    guard = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=RUN, budget_usd="0.1")
    reserve(guard)
    for budget in ("0.2", "0.05"):
        restart = LiveVerificationGuard(database, lambda: NOW, enabled=True, run_id=RUN, budget_usd=budget)
        with pytest.raises(LiveVerificationUnavailable, match="cannot be changed"):
            restart.initialize()
    assert guard.status()["nonvoice_attempts"] == 1


def test_nonvoice_startup_recovery_releases_slot_and_preserves_unknown_charge(database, guard):
    request_id = reserve(guard)
    restart = LiveVerificationGuard(database, lambda: NOW + timedelta(minutes=1), enabled=True, run_id=RUN)
    restart.recover()
    result = restart.status()["requests"][0]
    assert result["request_id"] == request_id
    assert result["status"] == "recovered_uncertain"
    assert result["active"] == 0
    assert result["charged_nanos"] == result["reserved_nanos"]
    reserve(restart)


def test_voice_reserves_remaining_budget_and_requires_server_closed_to_release(database, guard):
    first = reserve(guard)
    guard.finish(first, "succeeded", usage=usage(100, 1))
    voice = guard.reserve("voice", "gpt-live-1.1", 1000, 256, kind="voice")
    record = next(r for r in guard.status()["requests"] if r["request_id"] == voice)
    assert record["voice_deadline_at"] == (NOW + timedelta(seconds=60)).isoformat()
    assert record["reserved_nanos"] == 1_000_000_000 - 12500
    assert guard.status()["remaining_usd"] == "0"
    for status in ("succeeded", "timeout", "cancelled", "uncertain"):
        guard.finish(voice, status)
        assert guard.status()["active"] is True
        with pytest.raises(LiveVerificationUnavailable, match="active"):
            reserve(guard)
    with pytest.raises(LiveVerificationUnavailable, match="server confirmation"):
        guard.finish(voice, "closed")
    restart = LiveVerificationGuard(database, lambda: NOW + timedelta(minutes=2), enabled=True, run_id=str(uuid4()))
    restart.recover()
    assert restart.active_requests()[0]["status"] == "recovered_uncertain"
    with pytest.raises(LiveVerificationUnavailable, match="active"):
        reserve(restart)
    restart.finish(voice, "closed", usage={"seconds": 10.5, "active_seconds": 10, "paused_seconds": 0.5}, server_confirmed=True)
    assert restart.active_requests() == []
    record = next(r for r in guard.status()["requests"] if r["request_id"] == voice)
    assert json.loads(record["voice_usage_json"]) == {"seconds": 10.5, "active_seconds": 10, "paused_seconds": 0.5}
    assert record["charged_nanos"] == record["reserved_nanos"]
    with pytest.raises(LiveVerificationUnavailable, match="allowance"):
        guard.reserve("voice", "gpt-live-1.1", 1000, 256, kind="voice")


def test_voice_server_confirmation_can_record_safe_cost_overrun_and_block_future_work(guard):
    voice = guard.reserve("voice", "gpt-live-1.1", 1000, 256, kind="voice")
    guard.finish(voice, "closed", cost="1.01", server_confirmed=True)
    status = guard.status()
    assert status["active"] is False
    assert status["accounted_usd"] == "1.01"
    assert status["remaining_usd"] == "0"
    with pytest.raises(LiveVerificationUnavailable, match="budget"):
        reserve(guard)


def test_finish_is_idempotent_and_cannot_rewrite_or_reprice_known_result(guard):
    request_id = reserve(guard)
    guard.finish(request_id, "succeeded", usage=usage())
    guard.finish(request_id, "succeeded", usage=usage())
    for status, counters in (("failed", None), ("succeeded", usage(1, 0))):
        with pytest.raises(LiveVerificationUnavailable, match="already recorded"):
            guard.finish(request_id, status, usage=counters)
    with pytest.raises(LiveVerificationUnavailable, match="verified token"):
        guard.finish(request_id, "succeeded", cost="0")


def test_cancelled_context_manager_does_not_leave_nonvoice_slot_active(guard):
    async def run():
        async with guard.nonvoice("analyst", "gpt-6-luna", 1000, 256):
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    result = guard.status()["requests"][0]
    assert result["status"] == "uncertain"
    assert result["active"] == 0
    assert result["charged_nanos"] == 125000


def test_accounting_never_persists_content_or_raw_usage_fields(database, guard):
    request_id = reserve(guard)
    guard.finish(request_id, "succeeded", usage={**usage(), "secret": "noncredential-secret-sentinel",
                                               "audio": "audio-sentinel", "sdp": "sdp-sentinel"})
    with pytest.raises(LiveVerificationUnavailable, match="invalid"):
        guard.finish(request_id, "provider-body-secret-sentinel")
    with database.connect() as connection:
        text = repr([tuple(r) for r in connection.execute("SELECT * FROM live_verification_events")])
    assert "sentinel" not in text
    assert "sentinel" not in repr(guard.status())


def test_accounting_tables_are_append_only(database, guard):
    reserve(guard)
    for table in ("live_verification_runs", "live_verification_requests", "live_verification_events"):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            with database.connect() as connection:
                connection.execute("DELETE FROM " + table)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            with database.connect() as connection:
                key = "run_id" if table == "live_verification_runs" else "request_id"
                connection.execute("UPDATE " + table + " SET " + key + "=" + key)
    with database.connect() as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
