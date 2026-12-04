"""Append-only decision evidence, separate from the simulated trading ledger."""
import json


DECISION_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    symbol TEXT NOT NULL CHECK(symbol = 'AAPL'),
    account_id TEXT NOT NULL REFERENCES paper_accounts(id),
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_snapshots_account
    ON decision_snapshots(account_id, created_at);
CREATE TRIGGER IF NOT EXISTS decision_snapshots_no_replace
BEFORE INSERT ON decision_snapshots
WHEN EXISTS(SELECT 1 FROM decision_snapshots WHERE snapshot_id = NEW.snapshot_id)
BEGIN
    SELECT RAISE(ABORT, 'Decision snapshots are immutable');
END;
CREATE TRIGGER IF NOT EXISTS decision_snapshots_no_update
BEFORE UPDATE ON decision_snapshots BEGIN
    SELECT RAISE(ABORT, 'Decision snapshots are immutable');
END;
CREATE TRIGGER IF NOT EXISTS decision_snapshots_no_delete
BEFORE DELETE ON decision_snapshots BEGIN
    SELECT RAISE(ABORT, 'Decision snapshots are immutable');
END;
CREATE TABLE IF NOT EXISTS ai_decisions (
    decision_id TEXT PRIMARY KEY,
    snapshot_id TEXT REFERENCES decision_snapshots(snapshot_id),
    created_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'valid', 'invalid_output', 'invalid_decision', 'stale_snapshot',
        'missing_market_data', 'missing_account', 'provider_unavailable',
        'provider_timeout', 'missing_snapshot', 'incomplete_snapshot'
    )),
    action TEXT CHECK(action IS NULL OR action IN ('BUY', 'SELL', 'HOLD')),
    quantity INTEGER CHECK(quantity IS NULL OR (typeof(quantity) = 'integer' AND quantity >= 0)),
    explanation TEXT NOT NULL,
    provider_explanation TEXT,
    evidence_reference TEXT,
    validation_errors_json TEXT NOT NULL,
    provider_output_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_decisions_snapshot
    ON ai_decisions(snapshot_id, created_at);
CREATE TRIGGER IF NOT EXISTS ai_decisions_no_replace
BEFORE INSERT ON ai_decisions
WHEN EXISTS(SELECT 1 FROM ai_decisions WHERE decision_id = NEW.decision_id)
BEGIN
    SELECT RAISE(ABORT, 'Decision audit records are immutable');
END;
CREATE TRIGGER IF NOT EXISTS ai_decisions_no_update
BEFORE UPDATE ON ai_decisions BEGIN
    SELECT RAISE(ABORT, 'Decision audit records are immutable');
END;
CREATE TRIGGER IF NOT EXISTS ai_decisions_no_delete
BEFORE DELETE ON ai_decisions BEGIN
    SELECT RAISE(ABORT, 'Decision audit records are immutable');
END;
"""


def canonical_json(value):
    """Deterministic encoding also rejects NaN and Infinity in audit evidence."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class DecisionRepository:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def insert_snapshot(connection, snapshot):
        payload = canonical_json(snapshot)
        existing = connection.execute(
            "SELECT payload_json FROM decision_snapshots WHERE snapshot_id = ?",
            (snapshot["snapshot_id"],),
        ).fetchone()
        if existing:
            if existing["payload_json"] != payload:
                raise ValueError("Snapshot ID already belongs to different frozen evidence")
            return json.loads(existing["payload_json"])
        connection.execute(
            "INSERT INTO decision_snapshots(snapshot_id,created_at,symbol,account_id,payload_json) "
            "VALUES (?,?,?,?,?)",
            (snapshot["snapshot_id"], snapshot["created_at"], snapshot["symbol"],
             snapshot["account_id"], payload),
        )
        return json.loads(payload)

    @staticmethod
    def get_snapshot_on(connection, snapshot_id):
        row = connection.execute(
            "SELECT payload_json FROM decision_snapshots WHERE snapshot_id = ?", (snapshot_id,),
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def get_snapshot(self, snapshot_id):
        with self.database.connect() as connection:
            return self.get_snapshot_on(connection, snapshot_id)

    def insert_decision(self, record):
        values = {key: record.get(key) for key in (
            "decision_id", "snapshot_id", "created_at", "provider", "model", "status",
            "action", "quantity", "explanation", "provider_explanation", "evidence_reference",
        )}
        values["validation_errors_json"] = canonical_json(record.get("validation_errors", []))
        raw = record.get("provider_output")
        values["provider_output_json"] = canonical_json(raw) if raw is not None else None
        with self.database.connect() as connection:
            connection.execute(
                """INSERT INTO ai_decisions(
                       decision_id,snapshot_id,created_at,provider,model,status,action,quantity,
                       explanation,provider_explanation,evidence_reference,
                       validation_errors_json,provider_output_json)
                   VALUES (:decision_id,:snapshot_id,:created_at,:provider,:model,:status,:action,:quantity,
                           :explanation,:provider_explanation,:evidence_reference,
                           :validation_errors_json,:provider_output_json)""", values,
            )
        return self.get_decision(record["decision_id"])

    def get_decision(self, decision_id):
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM ai_decisions WHERE decision_id = ?", (decision_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["validation_errors"] = json.loads(result.pop("validation_errors_json"))
        raw = result.pop("provider_output_json")
        result["provider_output"] = json.loads(raw) if raw is not None else None
        return result
