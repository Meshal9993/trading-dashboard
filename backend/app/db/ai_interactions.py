"""Append-only chart PNG and grounded chat audit storage."""
import json

from backend.app.db.decisions import canonical_json


INTERACTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_vision_analyses (
    analysis_id TEXT PRIMARY KEY,
    snapshot_id TEXT REFERENCES decision_snapshots(snapshot_id),
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    image_png BLOB
);
CREATE INDEX IF NOT EXISTS idx_ai_vision_snapshot ON ai_vision_analyses(snapshot_id, created_at);
CREATE TABLE IF NOT EXISTS ai_chat_messages (
    message_id TEXT PRIMARY KEY,
    snapshot_id TEXT REFERENCES decision_snapshots(snapshot_id),
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_chat_snapshot ON ai_chat_messages(snapshot_id, created_at);
"""
for _table, _key in (("ai_vision_analyses", "analysis_id"), ("ai_chat_messages", "message_id")):
    INTERACTION_SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
BEGIN SELECT RAISE(ABORT, 'AI analysis evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
BEGIN SELECT RAISE(ABORT, 'AI analysis evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_replace BEFORE INSERT ON {_table}
WHEN EXISTS(SELECT 1 FROM {_table} WHERE {_key} = NEW.{_key})
BEGIN SELECT RAISE(ABORT, 'AI analysis evidence is immutable'); END;
"""


class InteractionRepository:
    def __init__(self, database):
        self.database = database

    def save_vision(self, record, image=None):
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO ai_vision_analyses(analysis_id,snapshot_id,created_at,payload_json,image_png) VALUES (?,?,?,?,?)",
                (record["analysis_id"], record["snapshot_id"], record["created_at"], canonical_json(record), image))
        return json.loads(canonical_json(record))

    def save_chat(self, record):
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO ai_chat_messages(message_id,snapshot_id,created_at,payload_json) VALUES (?,?,?,?)",
                (record["message_id"], record["snapshot_id"], record["created_at"], canonical_json(record)))
        return json.loads(canonical_json(record))

    def get_vision(self, analysis_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT payload_json FROM ai_vision_analyses WHERE analysis_id=?", (analysis_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_chat(self, message_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT payload_json FROM ai_chat_messages WHERE message_id=?", (message_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def image(self, analysis_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT image_png FROM ai_vision_analyses WHERE analysis_id=?", (analysis_id,)).fetchone()
        return bytes(row[0]) if row and row[0] is not None else None
