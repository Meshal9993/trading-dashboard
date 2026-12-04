"""Guarded orders use disposable SQLite and controlled observations only."""
import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from backend.app.db.ai_interactions import InteractionRepository
from backend.app.db.bot import BOT_SCHEMA, BotRepository
from backend.app.db.database import Database
from backend.app.db.decisions import DecisionRepository, canonical_json
from backend.app.db.observations import ObservationRepository
from backend.app.db.paper import PaperRepository
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.db.reviews import ReviewRepository
from backend.app.schemas.ai_interaction import VisionRequest
from backend.app.schemas.decision import SnapshotRequest
from backend.app.schemas.paper import PaperOrderRequest
from backend.app.schemas.review import ReviewRequest
from backend.app.services.ai_interactions import InteractionService
from backend.app.services.bot_execution import BotExecution, BotExecutionRejected
from backend.app.services.decision_provider import DeterministicMockProvider
from backend.app.services.decisions import DecisionService
from backend.app.services.history import HistoryService
from backend.app.services.paper import PaperTrading, execute_paper_order
from backend.app.services.review_provider import MockReviewerProvider
from backend.app.services.reviews import ReviewService
from backend.tests.test_ai_interactions import png

START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)


class ExecutionSession:
    def __init__(self, path, account_id="live"):
        self.account_id = account_id
        self.now = START + timedelta(minutes=3, seconds=10)
        self.database = Database(path)
        self.database.initialize()
        with self.database.connect() as connection:
            connection.executescript(BOT_SCHEMA)
        self.raw = RawObservationRepository(self.database)
        self.paper = PaperTrading(PaperRepository(self.database), lambda: self.now)
        history = HistoryService(self.raw, ObservationRepository(self.database))
        self.decisions = DecisionService(DecisionRepository(self.database), self.raw, history,
                                         self.paper, DeterministicMockProvider(), lambda: self.now)
        self.interactions = InteractionService(InteractionRepository(self.database), self.decisions.repository, lambda: self.now)
        self.reviews = ReviewService(ReviewRepository(self.database), self.decisions,
                                     self.interactions.repository, MockReviewerProvider(), lambda: self.now)
        self.repository = BotRepository(self.database)
        self.execution = BotExecution(self.repository, self.decisions, self.reviews, self.paper, lambda: self.now)
        self.paper.order_guard, self.paper.order_outcome = self.execution.guard, self.execution.outcome

    def seed(self):
        for minute, price in enumerate((101, 100, 101)):
            self.quote(minute, price, second=50, receipt=START + timedelta(minutes=minute + 1), observe=False)

    def quote(self, minute, price, *, second=12, receipt=None, observe=True, **correction):
        source = START + timedelta(minutes=minute, seconds=second)
        self.now = receipt or source
        return self.raw.record({"id": "AAPL", "time": int(source.timestamp() * 1000), "price": price,
                                "exchange": "NMS", "day_volume": str(1000 + minute * 100 + second)},
                               self.now, on_record=self.paper.observe_live if observe else None, **correction)

    def run(self, **changes):
        config = {"buy_quantity": 4, "sell_quantity": 1, "sell_all": False, **changes}
        run_id = str(uuid4())
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO bot_runs(id,request_id,account_id,strategy,symbol,timeframe,config_json,state,generation,"
                "started_at,market_started_at) VALUES (?,?,?,'sma-ai:1:2','AAPL','1m',?,'running',1,?,?)",
                (run_id, str(uuid4()), self.account_id, canonical_json(config), self.now.isoformat(), self.now.isoformat()))
        return self.run_record(run_id)

    def run_record(self, run_id):
        with self.database.connect() as connection:
            return self.repository.get_run_on(connection, run_id)

    def prepare(self, run, quantity=4):
        self.now = max(self.now, START + timedelta(minutes=3, seconds=10))
        frozen = self.decisions.create_snapshot(SnapshotRequest(account_id=self.account_id, short_period=1, long_period=2, order_quantity=quantity))
        analyst = asyncio.run(self.decisions.request(frozen["snapshot_id"]))
        vision = asyncio.run(self.interactions.analyze(VisionRequest(snapshot_id=frozen["snapshot_id"], image_data_url=png(frozen))))
        reviewed = asyncio.run(self.reviews.review(ReviewRequest(decision_id=analyst["decision_id"], vision_id=vision["analysis_id"])))
        step_id = str(uuid4())
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO bot_steps(id,run_id,account_id,strategy,symbol,timeframe,candle_timestamp,snapshot_id,state,"
                "decision_id,review_id,vision_id,created_at,updated_at) VALUES (?,?,?,'sma-ai:1:2','AAPL','1m',?,?,'analyzing',?,?,?,?,?)",
                (step_id, run["id"], self.account_id, frozen["candle"]["timestamp"], frozen["snapshot_id"], analyst["decision_id"],
                 reviewed["review_id"], vision["analysis_id"], self.now.isoformat(), self.now.isoformat()))
            step = self.repository.get_step_on(connection, step_id)
        return step, analyst, reviewed, frozen

    def enqueue(self, run, prepared):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self.execution.enqueue(connection, *prepared, run)

    def state(self):
        return self.paper.snapshot(self.account_id)

    def stop(self, run):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("UPDATE bot_runs SET state='stopped',generation=generation+1 WHERE id=?", (run["id"],))
            self.execution.cancel_run(connection, run, "Stopped by test owner")


def test_guarded_instructor_three_full_fills_and_balances_persist_after_restart(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed()
    setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run()
    buy = setup.prepare(run, 4)
    order = setup.enqueue(run, buy)
    assert setup.enqueue(run, buy)["id"] == order["id"]
    assert setup.state()["cash_micros"] == 1_000_000_000
    setup.quote(3, 100)
    assert (setup.state()["cash_micros"], setup.state()["shares"]) == (600_000_000, 4)

    setup.quote(3, 110, second=50)
    setup.now = START + timedelta(minutes=4)
    setup.paper.mark_live()
    assert setup.state()["pnl"]["current"]["unrealized_micros"] == 40_000_000
    setup.quote(4, 100, second=50)
    setup.now = START + timedelta(minutes=5, seconds=10)
    sell = setup.prepare(run, 1)
    setup.enqueue(run, sell)
    setup.quote(5, 110)
    assert (setup.state()["cash_micros"], setup.state()["shares"]) == (710_000_000, 3)
    assert setup.state()["pnl"]["current"]["realized_micros"] == 10_000_000
    assert setup.state()["pnl"]["current"]["unrealized_micros"] == 30_000_000

    setup.quote(5, 120, second=50)
    setup.quote(6, 105, second=50)
    setup.now = START + timedelta(minutes=7, seconds=10)
    setup.stop(run)
    closing_run = setup.run(sell_all=True)
    close = setup.prepare(closing_run, 3)
    setup.enqueue(closing_run, close)
    setup.quote(7, 105)
    final = setup.state()
    assert (final["cash_micros"], final["shares"]) == (1_025_000_000, 0)
    assert final["pnl"]["current"]["realized_micros"] == 25_000_000
    assert final["pnl"]["current"]["unrealized_micros"] == 0
    restarted = ExecutionSession(setup.database.path)
    restarted.now = setup.now
    assert restarted.state() == final
    with setup.database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM paper_fills").fetchone()[0] == 3
        assert connection.execute("SELECT count(*) FROM bot_order_links").fetchone()[0] == 3
        assert connection.execute("SELECT count(*) FROM bot_steps WHERE state='filled'").fetchone()[0] == 3


def test_stop_after_queue_rejects_pending_order_before_a_later_price(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run)
    order = setup.enqueue(run, prepared)
    setup.stop(run)
    setup.quote(3, 100)
    assert setup.state()["cash_micros"] == 1_000_000_000 and setup.state()["shares"] == 0
    assert setup.state()["orders"][0]["status"] == "rejected"
    assert setup.repository.get_step(prepared[0]["id"])["state"] == "skipped"


@pytest.mark.parametrize("change", ["cash", "manual_order", "expired", "generation"])
def test_prefill_rechecks_current_state_and_decision_before_moving_money(tmp_path, change):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run); setup.enqueue(run, prepared)
    if change == "cash":
        with setup.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cash_micros=999000000 WHERE id='live'")
    elif change == "manual_order":
        setup.paper.submit("live", PaperOrderRequest(request_id=uuid4(), side="buy", quantity=1))
    elif change == "generation":
        with setup.database.connect() as connection:
            connection.execute("UPDATE bot_runs SET generation=generation+1 WHERE id=?", (run["id"],))
    expected = 999_000_000 if change == "cash" else 1_000_000_000
    minute = 7 if change == "expired" else 3
    setup.quote(minute, 100)
    # A manual order can still fill through its original independent path.
    assert setup.state()["cash_micros"] == expected - (100_000_000 if change == "manual_order" else 0)
    assert setup.repository.get_step(prepared[0]["id"])["state"] == "skipped"


def test_observation_already_known_at_enqueue_cannot_fill_the_bot_order(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run)
    known = setup.quote(3, 100, second=11, observe=False)
    setup.enqueue(run, prepared)
    with setup.database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        setup.paper._observe(connection, "live", known.arrival_sequence)
    assert setup.state()["shares"] == 0
    assert setup.repository.get_step(prepared[0]["id"])["state"] == "order_pending"
    setup.quote(3, 101, second=12)
    assert setup.state()["shares"] == 4


def test_late_prior_candle_observation_defers_then_next_eligible_price_fills(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run); setup.enqueue(run, prepared)
    setup.quote(2, 999, second=55, receipt=START + timedelta(minutes=3, seconds=12))
    assert setup.state()["shares"] == 0 and setup.state()["orders"][0]["status"] == "pending"
    assert setup.repository.get_step(prepared[0]["id"])["state"] == "order_pending"
    setup.quote(3, 100, second=13)
    assert (setup.state()["cash_micros"], setup.state()["shares"]) == (600_000_000, 4)


@pytest.mark.parametrize("equal_receipt_clock", [False, True])
def test_replay_uses_revealed_cursor_not_saved_future_tape_as_submission_boundary(tmp_path, equal_receipt_clock):
    replay_id = str(uuid4())
    setup = ExecutionSession(tmp_path / "bot.sqlite3", replay_id)
    setup.seed()
    # Distinct arrival sequence remains decisive when receipt timestamps tie.
    future = setup.quote(3, 100, second=0 if equal_receipt_clock else 12, observe=False)
    with setup.database.connect() as connection:
        connection.execute(
            "INSERT INTO paper_accounts(id,replay_start,replay_end,high_water,cursor,newest_source_ms) VALUES (?,?,?,?,?,?)",
            (replay_id, START.isoformat(), (START + timedelta(hours=1)).isoformat(),
             future.arrival_sequence, future.arrival_sequence - 1,
             int((START + timedelta(minutes=2, seconds=50)).timestamp() * 1000)))
    setup.now = START + timedelta(days=3)
    run = setup.run(); prepared = setup.prepare(run); order = setup.enqueue(run, prepared)
    with setup.database.connect() as connection:
        boundary = connection.execute("SELECT queued_sequence FROM bot_order_links WHERE order_id=?", (order["id"],)).fetchone()[0]
        assert boundary == future.arrival_sequence - 1
    setup.now += timedelta(seconds=1)
    with setup.database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        setup.paper._observe(connection, replay_id, future.arrival_sequence)
    assert (setup.state()["cash_micros"], setup.state()["shares"]) == (600_000_000, 4)
    step = setup.repository.get_step(prepared[0]["id"])
    assert step["state"] == "filled" and step["account_state"]["pnl"]["current"]["valuation_status"] == "priced"


def test_fill_and_bot_audit_failure_roll_back_together(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run); setup.enqueue(run, prepared)
    with setup.database.connect() as connection:
        connection.execute("CREATE TRIGGER fail_bot_fill BEFORE INSERT ON bot_events WHEN NEW.kind='filled' BEGIN SELECT RAISE(ABORT,'Constructed audit failure'); END")
        arrivals_before = connection.execute("SELECT count(*) FROM observation_arrivals").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError, match="Constructed audit failure"):
        setup.quote(3, 100)
    assert setup.state()["cash_micros"] == 1_000_000_000 and setup.state()["shares"] == 0
    assert setup.state()["orders"][0]["status"] == "pending"
    assert setup.repository.get_step(prepared[0]["id"])["state"] == "order_pending"
    with setup.database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM paper_fills").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM observation_arrivals").fetchone()[0] == arrivals_before


def test_stale_shared_execution_item_cannot_fill_twice_or_rewrite_final_status(tmp_path):
    setup = ExecutionSession(tmp_path / "bot.sqlite3")
    setup.seed(); setup.now = START + timedelta(minutes=3, seconds=10)
    run = setup.run(); prepared = setup.prepare(run); stale_order = setup.enqueue(run, prepared)
    quote = setup.quote(3, 100)
    before = setup.state()
    with setup.database.connect() as connection:
        observation = setup.paper.repository.observation(connection, quote.arrival_sequence)
        execute_paper_order(setup.paper.repository, setup.paper.pnl, connection, stale_order,
                            setup.paper.account(connection, "live"), observation, 100_000_000, setup.now.isoformat(),
                            guard=setup.execution.guard, on_result=setup.execution.outcome)
    assert setup.state() == before
