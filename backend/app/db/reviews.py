"""Durable, single-attempt review claims and append-only final audit records."""
import json

from backend.app.db.decisions import canonical_json

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_review_claims (
    decision_id TEXT PRIMARY KEY REFERENCES ai_decisions(decision_id),
    review_id TEXT NOT NULL UNIQUE,
    vision_id TEXT,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision_reviews (
    review_id TEXT PRIMARY KEY REFERENCES decision_review_claims(review_id),
    decision_id TEXT NOT NULL UNIQUE REFERENCES ai_decisions(decision_id),
    snapshot_id TEXT REFERENCES decision_snapshots(snapshot_id),
    completed_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_reviews_snapshot ON decision_reviews(snapshot_id, completed_at);
"""
for _table, _key in (("decision_review_claims", "decision_id"), ("decision_reviews", "review_id")):
    REVIEW_SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
BEGIN SELECT RAISE(ABORT, 'Decision review evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
BEGIN SELECT RAISE(ABORT, 'Decision review evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_replace BEFORE INSERT ON {_table}
WHEN EXISTS(SELECT 1 FROM {_table} WHERE decision_id = NEW.decision_id OR review_id = NEW.review_id)
BEGIN SELECT RAISE(ABORT, 'Decision review evidence is immutable'); END;
"""


class ReviewRepository:
    def __init__(self, database):
        self.database = database

    def claim(self, record):
        """Return (owned, saved claim, final result) after serializing duplicate requests."""
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT payload_json FROM decision_review_claims WHERE decision_id=?",
                                     (record["decision_id"],)).fetchone()
            if row:
                claim = json.loads(row[0])
                final = connection.execute("SELECT payload_json FROM decision_reviews WHERE decision_id=?",
                                           (record["decision_id"],)).fetchone()
                return False, claim, json.loads(final[0]) if final else None
            connection.execute(
                "INSERT INTO decision_review_claims(decision_id,review_id,vision_id,created_at,payload_json) VALUES (?,?,?,?,?)",
                (record["decision_id"], record["review_id"], record["vision_id"], record["created_at"], canonical_json(record)))
            return True, json.loads(canonical_json(record)), None

    def finish(self, record):
        """A recovered interruption wins over a late reply from an earlier process."""
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute("SELECT payload_json FROM decision_reviews WHERE decision_id=?",
                                          (record["decision_id"],)).fetchone()
            if existing:
                return json.loads(existing[0])
            connection.execute(
                "INSERT INTO decision_reviews(review_id,decision_id,snapshot_id,completed_at,payload_json) VALUES (?,?,?,?,?)",
                (record["review_id"], record["decision_id"], record["snapshot_id"], record["completed_at"], canonical_json(record)))
        return json.loads(canonical_json(record))

    def get_review(self, review_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT payload_json FROM decision_reviews WHERE review_id=?", (review_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_for_decision(self, decision_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT payload_json FROM decision_reviews WHERE decision_id=?", (decision_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_claim(self, *, decision_id=None, review_id=None):
        key, value = ("decision_id", decision_id) if decision_id is not None else ("review_id", review_id)
        with self.database.connect() as connection:
            row = connection.execute("SELECT payload_json FROM decision_review_claims WHERE " + key + "=?", (value,)).fetchone()
        return json.loads(row[0]) if row else None

    def incomplete(self):
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT c.payload_json FROM decision_review_claims c LEFT JOIN decision_reviews r USING(decision_id) "
                "WHERE r.review_id IS NULL ORDER BY c.created_at,c.decision_id").fetchall()
        return [json.loads(row[0]) for row in rows]
