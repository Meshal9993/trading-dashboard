"""Durable automation ownership, candle deduplication and immutable event audit."""
import json
from uuid import uuid4

from backend.app.db.decisions import canonical_json

BOT_SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_runs (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    account_id TEXT NOT NULL REFERENCES paper_accounts(id),
    strategy TEXT NOT NULL,
    symbol TEXT NOT NULL CHECK(symbol='AAPL'),
    timeframe TEXT NOT NULL,
    config_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('running','stopped')),
    generation INTEGER NOT NULL CHECK(generation>0),
    started_at TEXT NOT NULL,
    market_started_at TEXT NOT NULL,
    stopped_at TEXT,
    baseline_candle TEXT,
    last_candle TEXT,
    reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_running_bot_per_account
    ON bot_runs(account_id) WHERE state='running';
CREATE TABLE IF NOT EXISTS bot_start_requests (
    request_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES bot_runs(id),
    config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bot_steps (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES bot_runs(id),
    account_id TEXT NOT NULL REFERENCES paper_accounts(id),
    strategy TEXT NOT NULL,
    symbol TEXT NOT NULL CHECK(symbol='AAPL'),
    timeframe TEXT NOT NULL,
    candle_timestamp TEXT NOT NULL,
    snapshot_id TEXT REFERENCES decision_snapshots(snapshot_id),
    state TEXT NOT NULL CHECK(state IN ('awaiting_image','analyzing','order_pending','filled','skipped','interrupted')),
    decision_id TEXT REFERENCES ai_decisions(decision_id),
    review_id TEXT REFERENCES decision_reviews(review_id),
    vision_id TEXT REFERENCES ai_vision_analyses(analysis_id),
    order_id INTEGER REFERENCES paper_orders(id),
    action TEXT,
    reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    queued_sequence INTEGER,
    account_state_json TEXT,
    UNIQUE(account_id,strategy,symbol,timeframe,candle_timestamp)
);
CREATE TABLE IF NOT EXISTS bot_order_links (
    order_id INTEGER PRIMARY KEY REFERENCES paper_orders(id),
    step_id TEXT NOT NULL UNIQUE REFERENCES bot_steps(id),
    run_id TEXT NOT NULL REFERENCES bot_runs(id),
    generation INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL REFERENCES decision_snapshots(snapshot_id),
    decision_id TEXT NOT NULL REFERENCES ai_decisions(decision_id),
    review_id TEXT NOT NULL REFERENCES decision_reviews(review_id),
    created_at TEXT NOT NULL,
    queued_sequence INTEGER NOT NULL,
    expected_account_json TEXT
);
CREATE TABLE IF NOT EXISTS bot_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES bot_runs(id),
    step_id TEXT REFERENCES bot_steps(id),
    kind TEXT NOT NULL,
    event_time TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bot_steps_run ON bot_steps(run_id,created_at);
CREATE INDEX IF NOT EXISTS idx_bot_events_run ON bot_events(run_id,id);
CREATE TRIGGER IF NOT EXISTS bot_events_no_update BEFORE UPDATE ON bot_events
BEGIN SELECT RAISE(ABORT,'Bot event history is immutable'); END;
CREATE TRIGGER IF NOT EXISTS bot_events_no_delete BEFORE DELETE ON bot_events
BEGIN SELECT RAISE(ABORT,'Bot event history is immutable'); END;
CREATE TRIGGER IF NOT EXISTS bot_events_no_replace BEFORE INSERT ON bot_events
WHEN EXISTS(SELECT 1 FROM bot_events WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Bot event history is immutable'); END;
"""

for _table, _identity in (("bot_start_requests", "request_id"), ("bot_order_links", "order_id")):
    _conflict = "request_id=NEW.request_id" if _table == "bot_start_requests" else "order_id=NEW.order_id OR step_id=NEW.step_id"
    BOT_SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
BEGIN SELECT RAISE(ABORT,'Bot ownership evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
BEGIN SELECT RAISE(ABORT,'Bot ownership evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_replace BEFORE INSERT ON {_table}
WHEN EXISTS(SELECT 1 FROM {_table} WHERE {_conflict})
BEGIN SELECT RAISE(ABORT,'Bot ownership evidence is immutable'); END;
"""
class BotRepository:
    STEP_COLUMNS = {"snapshot_id", "state", "decision_id", "review_id", "vision_id", "order_id",
                    "action", "reason", "updated_at", "queued_sequence", "account_state_json"}

    def __init__(self, database):
        self.database = database

    @staticmethod
    def decode_run(row):
        if row is None:
            return None
        value = dict(row)
        value["config"] = json.loads(value.pop("config_json"))
        return value

    @staticmethod
    def decode_step(row):
        if row is None:
            return None
        value = dict(row)
        account = value.pop("account_state_json")
        value["account_state"] = json.loads(account) if account else None
        return value

    @classmethod
    def get_run_on(cls, connection, run_id):
        return cls.decode_run(connection.execute("SELECT * FROM bot_runs WHERE id=?", (run_id,)).fetchone())

    @classmethod
    def get_step_on(cls, connection, step_id):
        return cls.decode_step(connection.execute("SELECT * FROM bot_steps WHERE id=?", (step_id,)).fetchone())

    def get_step(self, step_id):
        with self.database.connect() as connection:
            return self.get_step_on(connection, step_id)

    @staticmethod
    def event(connection, run_id, step_id, kind, event_time, payload):
        connection.execute("INSERT INTO bot_events(run_id,step_id,kind,event_time,payload_json) VALUES (?,?,?,?,?)",
                           (run_id, step_id, kind, event_time, canonical_json(payload)))

    @classmethod
    def update_step(cls, connection, step_id, **fields):
        if not fields or not set(fields).issubset(cls.STEP_COLUMNS):
            raise ValueError("Unsupported bot step update")
        columns = list(fields)
        connection.execute("UPDATE bot_steps SET " + ",".join(column + "=?" for column in columns) + " WHERE id=?",
                           tuple(fields[column] for column in columns) + (step_id,))

    def running(self):
        with self.database.connect() as connection:
            return [self.decode_run(row) for row in connection.execute("SELECT * FROM bot_runs WHERE state='running'")]

    def claim_step(self, run, candle, now):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self.get_run_on(connection, run["id"])
            if current is None or current["state"] != "running" or current["generation"] != run["generation"]:
                return None
            if current["last_candle"] is not None and candle <= current["last_candle"]:
                return None
            existing = connection.execute(
                "SELECT id FROM bot_steps WHERE account_id=? AND strategy=? AND symbol=? AND timeframe=? AND candle_timestamp=?",
                (run["account_id"], run["strategy"], run["symbol"], run["timeframe"], candle)).fetchone()
            connection.execute("UPDATE bot_runs SET last_candle=? WHERE id=?", (candle, run["id"]))
            if existing:
                return None
            step_id = str(uuid4())
            connection.execute(
                """INSERT INTO bot_steps(id,run_id,account_id,strategy,symbol,timeframe,candle_timestamp,state,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,'awaiting_image',?,?)""",
                (step_id, run["id"], run["account_id"], run["strategy"], run["symbol"], run["timeframe"], candle, now, now))
            self.event(connection, run["id"], step_id, "step_claimed", now, {"candle_timestamp": candle})
            return self.get_step_on(connection, step_id)
