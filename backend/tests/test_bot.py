"""Automation coordinator checks use isolated SQLite and constructed market events."""
import asyncio
import copy
import sqlite3
from datetime import timedelta
from uuid import uuid4

import pytest

from backend.app.db.bot import BOT_SCHEMA, BotRepository
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.schemas.bot import BotStartRequest
from backend.app.schemas.paper import PaperOrderRequest
from backend.app.services.bot import BotFailure, BotService
from backend.app.services.decision_provider import DeterministicMockProvider
from backend.app.services.interaction_providers import MockVisionProvider
from backend.tests.test_ai_interactions import TextDouble, VisionDouble, png
from backend.tests.test_decisions import START, FixedProvider, Session
from backend.tests.test_reviews import ReviewerDouble


class Workstation:
    def __init__(self, path, *, analyst=None, reviewer=None, vision=None, now=None):
        self.now = now or START + timedelta(minutes=4, seconds=10)
        self.app = create_app(path, feed_enabled=False, stream_enabled=False, stream_clock=lambda: self.now,
                              decision_provider=analyst, reviewer_provider=reviewer, vision_provider=vision)
        self.database = self.app.state.database
        self.database.initialize()
        with self.database.connect() as connection:
            connection.executescript(BOT_SCHEMA)
        self.paper = self.app.state.paper
        self.paper.initialize_live()
        self.raw = RawObservationRepository(self.database)
        self.bot = BotService(BotRepository(self.database), self.app.state.decisions, self.app.state.interactions,
                              self.app.state.reviews, self.paper, lambda: self.now)

    def seed(self):
        for minute, close in enumerate([13, 10, 7, 13]):
            Session.quote(self.raw, minute, close)

    def start(self, **changes):
        return self.bot.start(BotStartRequest(request_id=str(uuid4()), short_period=2, long_period=3, **changes))

    def completed_cross(self):
        Session.quote(self.raw, 4, 19)
        self.now = START + timedelta(minutes=5, seconds=10)
        self.bot.discover_all()
        pending = self.bot.status()["pending_step"]
        assert pending is not None
        return pending

    def analyze(self, pending):
        return asyncio.run(self.bot.analyze(pending["step_id"], png(pending["snapshot"])))

    def later_price(self, price=20):
        self.now += timedelta(seconds=2)
        counter = int(self.raw.arrivals()[-1]["source_fields"].get("day_volume", "0")) + 10
        self.raw.record({"id": "AAPL", "time": int(self.now.timestamp() * 1000), "price": price,
                         "exchange": "NMS", "day_volume": str(counter)}, self.now, on_record=self.paper.observe_live)

    def table(self, name):
        with self.database.connect() as connection:
            return [tuple(row) for row in connection.execute("SELECT * FROM " + name + " ORDER BY rowid")]


def test_start_waits_for_new_candle_and_one_step_is_claimed_across_repeated_discovery(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    state = fixture.start()
    assert state["run"]["state"] == "running"
    fixture.bot.discover_all()
    assert fixture.bot.status()["steps"] == []
    first = fixture.completed_cross()
    fixture.bot.discover_all()
    assert fixture.bot.status()["pending_step"] == first
    assert len(fixture.table("bot_steps")) == 1
    assert fixture.paper.snapshot("live")["orders"] == []


def test_start_request_and_active_configuration_are_idempotent(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    request = BotStartRequest(request_id=str(uuid4()), short_period=2, long_period=3)
    first = fixture.bot.start(request)
    assert fixture.bot.start(request)["run"]["id"] == first["run"]["id"]
    assert fixture.start()["run"]["id"] == first["run"]["id"]
    with pytest.raises(BotFailure) as error:
        fixture.start(buy_quantity=4)
    assert error.value.http_status == 409
    fixture.bot.stop(first["run"]["id"])
    assert fixture.bot.start(request)["run"]["state"] == "stopped"


def test_approved_order_waits_for_later_observation_and_retries_do_not_double_fill(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    fixture.start(buy_quantity=4)
    pending = fixture.completed_cross()
    first = fixture.analyze(pending)
    assert first["state"] == "order_pending"
    assert fixture.paper.snapshot("live")["cash_micros"] == 1_000_000_000
    assert fixture.analyze(pending)["order_id"] == first["order_id"]
    assert len(fixture.table("ai_decisions")) == len(fixture.table("decision_reviews")) == 1
    fixture.later_price(100)
    state = fixture.bot.status()
    assert (state["account"]["cash_micros"], state["account"]["shares"]) == (600_000_000, 4)
    assert state["steps"][0]["state"] == "filled"
    fixture.analyze(pending)
    fixture.later_price(110)
    assert len(fixture.table("paper_orders")) == len(fixture.table("paper_fills")) == 1


def test_pending_bot_order_expires_without_a_new_market_observation(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed(); fixture.start()
    pending = fixture.completed_cross()
    assert fixture.analyze(pending)["state"] == "order_pending"
    before_arrivals = fixture.table("observation_arrivals")
    fixture.now += timedelta(seconds=181)
    fixture.bot.discover_all()
    state = fixture.bot.status()
    assert state["steps"][0]["state"] == "skipped"
    assert state["account"]["orders"][0]["status"] == "rejected"
    assert "expired" in state["account"]["orders"][0]["rejection_reason"]
    assert state["account"]["cash_micros"] == 1_000_000_000 and state["account"]["shares"] == 0
    assert fixture.table("observation_arrivals") == before_arrivals
    assert fixture.table("paper_fills") == []
    fixture.later_price(110)
    assert len(fixture.table("paper_orders")) == 1 and fixture.table("paper_fills") == []


def test_stop_cancels_queued_order_before_price_arrives_and_preserves_manual_orders(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    run = fixture.start()["run"]
    pending = fixture.completed_cross()
    fixture.analyze(pending)
    stopped = fixture.bot.stop(run["id"])
    assert stopped["run"]["state"] == "stopped"
    fixture.later_price()
    state = fixture.paper.snapshot("live")
    assert state["cash_micros"] == 1_000_000_000 and state["shares"] == 0
    assert state["orders"][0]["status"] == "rejected"
    assert len(fixture.table("paper_fills")) == 0
    assert fixture.bot.stop(run["id"])["run"]["state"] == "stopped"


def test_stop_while_analyst_is_awaiting_prevents_review_and_order(tmp_path):
    provider = FixedProvider()
    fixture = Workstation(tmp_path / "bot.sqlite3", analyst=provider)
    fixture.seed()
    run = fixture.start()["run"]
    pending = fixture.completed_cross()

    async def delayed(frozen):
        fixture.bot.stop(run["id"])
        return {"action": "BUY", "quantity": 1, "explanation": "Constructed reply after Stop."}

    provider.decide = delayed
    result = fixture.analyze(pending)
    assert result["state"] == "skipped" and result["reason"] == "user_stop"
    assert len(fixture.table("paper_orders")) == 0
    assert len(fixture.table("decision_reviews")) == 0
    assert len(fixture.table("ai_decisions")) == 1


def test_cancelled_analysis_is_audited_and_never_retried_into_an_order(tmp_path):
    provider = FixedProvider()
    fixture = Workstation(tmp_path / "bot.sqlite3", analyst=provider)
    fixture.seed(); fixture.start()
    pending = fixture.completed_cross()
    calls = []

    async def exercise():
        entered = asyncio.Event()

        async def blocked(frozen):
            calls.append(frozen["snapshot_id"])
            entered.set()
            await asyncio.Event().wait()

        provider.decide = blocked
        task = asyncio.create_task(fixture.bot.analyze(pending["step_id"], png(pending["snapshot"])))
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    step = fixture.bot.status()["steps"][0]
    assert step["state"] == "interrupted" and step["reason"] == "analysis_interrupted"
    assert fixture.analyze(pending)["state"] == "interrupted"
    assert len(calls) == 1 and fixture.paper.snapshot("live")["orders"] == []


@pytest.mark.parametrize("table", ["bot_start_requests", "bot_order_links"])
@pytest.mark.parametrize("operation", ["UPDATE {table} SET {key}={key}", "DELETE FROM {table}",
                                       "INSERT OR REPLACE INTO {table} SELECT * FROM {table}"])
def test_start_ownership_and_order_links_are_immutable(tmp_path, table, operation):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed(); fixture.start()
    fixture.analyze(fixture.completed_cross())
    key = "request_id" if table == "bot_start_requests" else "order_id"
    before = fixture.table(table)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with fixture.database.connect() as connection:
            connection.execute("PRAGMA recursive_triggers=OFF")
            connection.execute(operation.format(table=table, key=key))
    assert fixture.table(table) == before


def test_stop_after_reviewer_approval_discards_reply_without_execution(tmp_path):
    reviewer = ReviewerDouble()
    fixture = Workstation(tmp_path / "bot.sqlite3", reviewer=reviewer)
    fixture.seed()
    run = fixture.start()["run"]
    pending = fixture.completed_cross()
    original = reviewer.review

    async def late_review(context):
        fixture.bot.stop(run["id"])
        return await original(context)

    reviewer.review = late_review
    result = fixture.analyze(pending)
    assert result["state"] == "skipped" and result["reason"] == "user_stop"
    assert result["review"]["final_status"] == "approved"
    assert fixture.paper.snapshot("live")["orders"] == []


def test_snapshot_that_becomes_stale_during_analyst_reply_is_skipped(tmp_path):
    provider = FixedProvider()
    fixture = Workstation(tmp_path / "bot.sqlite3", analyst=provider)
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()

    async def expired_reply(frozen):
        fixture.now += timedelta(seconds=181)
        return {"action": "BUY", "quantity": 1, "explanation": "Constructed expired response."}

    provider.decide = expired_reply
    result = fixture.analyze(pending)
    assert result["state"] == "skipped" and result["reason"] == "analyst_stale_snapshot"
    assert fixture.paper.snapshot("live")["orders"] == []


def test_account_change_after_snapshot_prevents_bot_order_without_cancelling_manual_order(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    fixture.paper.submit("live", PaperOrderRequest(request_id=uuid4(), side="buy", quantity=2))
    result = fixture.analyze(pending)
    assert result["state"] == "skipped"
    account = fixture.paper.snapshot("live")
    assert len(account["orders"]) == 1 and account["orders"][0]["status"] == "pending"
    assert fixture.table("bot_order_links") == []


def test_concurrent_analysis_retry_does_not_repeat_provider_calls(tmp_path):
    provider = VisionDouble()
    provider.timeout_seconds = 5
    fixture = Workstation(tmp_path / "bot.sqlite3", vision=provider)
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    original = provider.analyze

    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked(frozen, image):
            entered.set()
            await release.wait()
            return await original(frozen, image)

        provider.analyze = blocked
        first = asyncio.create_task(fixture.bot.analyze(pending["step_id"], png(pending["snapshot"])))
        await entered.wait()
        with pytest.raises(BotFailure) as error:
            await fixture.bot.analyze(pending["step_id"], png(pending["snapshot"]))
        assert error.value.http_status == 409
        release.set()
        assert (await first)["state"] == "order_pending"

    asyncio.run(exercise())
    assert len(provider.calls) == 1
    assert len(fixture.table("ai_decisions")) == len(fixture.table("paper_orders")) == 1


def test_stop_preserves_a_separately_submitted_manual_order(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    run = fixture.start()["run"]
    fixture.analyze(fixture.completed_cross())
    fixture.paper.submit("live", PaperOrderRequest(request_id=uuid4(), side="buy", quantity=2))
    fixture.bot.stop(run["id"])
    orders = fixture.paper.snapshot("live")["orders"]
    assert [order["status"] for order in orders] == ["pending", "rejected"]
    fixture.later_price(100)
    account = fixture.paper.snapshot("live")
    assert (account["cash_micros"], account["shares"]) == (800_000_000, 2)
    assert len(fixture.table("paper_fills")) == 1


@pytest.mark.parametrize("reason", ["capture_unavailable", "capture_failed", "snapshot_mismatch"])
def test_capture_failure_is_durable_and_cannot_be_retried_into_an_order(tmp_path, reason):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    assert fixture.bot.capture_failure(pending["step_id"], reason)["state"] == "skipped"
    assert fixture.analyze(pending)["reason"] == reason
    assert len(fixture.table("ai_decisions")) == len(fixture.table("paper_orders")) == 0


def test_capture_timeout_never_analyzes_or_orders(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    fixture.now += timedelta(seconds=31)
    fixture.bot.discover_all()
    result = fixture.analyze(pending)
    assert result["state"] == "skipped" and result["reason"] == "capture_timeout"
    assert len(fixture.table("paper_orders")) == 0


def test_capture_timeout_is_enforced_atomically_without_a_discovery_tick(tmp_path):
    fixture = Workstation(tmp_path / "bot.sqlite3")
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    fixture.now += timedelta(seconds=31)
    result = fixture.analyze(pending)
    assert result["reason"] == "capture_timeout"
    assert len(fixture.table("ai_vision_analyses")) == 0


@pytest.mark.parametrize("provider,kind", [
    (FixedProvider(reply={"action": "HOLD", "quantity": 0, "explanation": "Controlled disagreement."}), "analyst"),
    (FixedProvider(reply={"action": "BUY", "quantity": 100, "explanation": "Unsafe quantity."}), "analyst"),
    (FixedProvider(error=RuntimeError("Private provider detail")), "analyst"),
    (FixedProvider(delay=.2), "analyst"),
    (ReviewerDouble("REJECT", "insufficient_evidence"), "reviewer"),
    (ReviewerDouble(error=RuntimeError("Private reviewer detail")), "reviewer"),
    (ReviewerDouble(delay=.2), "reviewer"),
    (VisionDouble(reply={"action": "BUY"}), "vision"),
])
def test_model_disagreement_failures_and_invalid_outputs_skip_without_trading(tmp_path, provider, kind):
    options = {kind: provider}
    fixture = Workstation(tmp_path / "bot.sqlite3", **options)
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    result = fixture.analyze(pending)
    assert result["state"] == "skipped"
    assert "Private" not in result["reason"]
    assert fixture.paper.snapshot("live")["orders"] == []
    assert len(fixture.table("paper_fills")) == 0


def test_restart_stops_unfinished_bot_and_preserves_balances_and_candle_deduplication(tmp_path):
    path = tmp_path / "bot.sqlite3"
    fixture = Workstation(path)
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    fixture.analyze(pending)
    restarted = Workstation(path, now=fixture.now)
    restarted.bot.recover_incomplete()
    assert restarted.bot.status()["run"]["state"] == "stopped"
    restarted.later_price()
    assert restarted.paper.snapshot("live")["cash_micros"] == 1_000_000_000
    assert len(restarted.table("paper_fills")) == 0
    restarted.start()
    restarted.bot.discover_all()
    assert len(restarted.table("bot_steps")) == 1


def test_restart_marks_an_interrupted_analysis_without_recurring_model_calls(tmp_path):
    path = tmp_path / "bot.sqlite3"
    fixture = Workstation(path)
    fixture.seed()
    fixture.start()
    pending = fixture.completed_cross()
    with fixture.database.connect() as connection:
        fixture.bot.repository.update_step(connection, pending["step_id"], state="analyzing")
    restarted = Workstation(path, now=fixture.now)
    restarted.bot.recover_incomplete()
    result = restarted.analyze(pending)
    assert result["state"] == "interrupted" and result["reason"] == "backend_restart"
    assert len(restarted.table("ai_decisions")) == len(restarted.table("paper_orders")) == 0


def test_completed_account_and_exactly_one_fill_survive_restart(tmp_path):
    path = tmp_path / "bot.sqlite3"
    fixture = Workstation(path)
    fixture.seed()
    fixture.start(buy_quantity=4)
    fixture.analyze(fixture.completed_cross())
    fixture.later_price(100)
    before = fixture.table("paper_accounts")
    restart = Workstation(path, now=fixture.now)
    restart.bot.recover_incomplete()
    assert restart.table("paper_accounts") == before
    assert len(restart.table("paper_fills")) == 1


def test_instructor_accounting_example_through_reviewed_automation(tmp_path):
    """Constructed signals and provider HOLD preserve the exact three-fill example."""
    intermediate_up = (START + timedelta(minutes=6)).isoformat().replace("+00:00", "Z")

    class Analyst(DeterministicMockProvider):
        async def decide(self, frozen):
            if frozen["candle"]["timestamp"] == intermediate_up:
                return {"action": "HOLD", "quantity": 0, "explanation": "Constructed no-trade intermediate crossover."}
            return await super().decide(frozen)

    class Vision(MockVisionProvider):
        async def analyze(self, frozen, image):
            reply = await super().analyze(frozen, image)
            if frozen["candle"]["timestamp"] == intermediate_up:
                reply["action"] = "HOLD"
            return reply

    fixture = Workstation(tmp_path / "example.sqlite3", analyst=Analyst(), vision=Vision(),
                          now=START + timedelta(minutes=2, seconds=10))
    for minute, close in enumerate([100, 99]):
        Session.quote(fixture.raw, minute, close)
    settings = {"request_id": str(uuid4()), "short_period": 1, "long_period": 2,
                "buy_quantity": 4, "sell_quantity": 1}
    run = fixture.bot.start(BotStartRequest(**settings))["run"]

    def completed(minute, close):
        fixture.now = START + timedelta(minutes=minute + 1, seconds=10)
        event = START + timedelta(minutes=minute, seconds=50)
        counter = int(fixture.raw.arrivals()[-1]["source_fields"].get("day_volume", "0")) + 10
        fixture.raw.record({"id": "AAPL", "time": int(event.timestamp() * 1000), "price": close,
                            "exchange": "NMS", "day_volume": str(counter)},
                           START + timedelta(minutes=minute + 1), on_record=fixture.paper.observe_live)
        fixture.bot.discover_all()
        pending = fixture.bot.status()["pending_step"]
        assert pending
        return fixture.analyze(pending)

    assert completed(2, 100)["state"] == "order_pending"
    fixture.later_price(100)
    assert (fixture.paper.snapshot("live")["cash_micros"], fixture.paper.snapshot("live")["shares"]) == (600_000_000, 4)
    assert completed(3, 110)["state"] == "skipped"
    assert fixture.paper.snapshot("live")["pnl"]["current"]["unrealized_micros"] == 40_000_000
    assert completed(4, 100)["state"] == "order_pending"
    fixture.later_price(110)
    account = fixture.paper.snapshot("live")
    assert (account["cash_micros"], account["shares"]) == (710_000_000, 3)
    assert account["pnl"]["current"]["realized_micros"] == 10_000_000
    assert completed(5, 95)["state"] == "skipped"
    assert fixture.paper.snapshot("live")["pnl"]["current"]["total_micros"] == -5_000_000
    assert completed(6, 120)["state"] == "skipped"
    fixture.bot.stop(run["id"])
    fixture.bot.start(BotStartRequest(**dict(settings, request_id=str(uuid4()), sell_all=True)))
    assert completed(7, 105)["state"] == "order_pending"
    fixture.later_price(105)
    account = fixture.paper.snapshot("live")
    assert (account["cash_micros"], account["shares"]) == (1_025_000_000, 0)
    assert account["pnl"]["current"]["realized_micros"] == 25_000_000
    assert account["pnl"]["current"]["unrealized_micros"] == 0
    assert len(fixture.table("paper_fills")) == 3
