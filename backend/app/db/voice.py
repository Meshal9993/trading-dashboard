"""Immutable voice context and local lifecycle; never store audio, SDP or keys."""
import json

from backend.app.db.decisions import canonical_json

VOICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_sessions (
    session_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES decision_snapshots(snapshot_id),
    decision_id TEXT REFERENCES ai_decisions(decision_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    provider TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    status TEXT NOT NULL,
    explanation TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voice_events_session ON voice_events(session_id,id);
CREATE TABLE IF NOT EXISTS voice_monitor_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    status TEXT NOT NULL,
    remote_id TEXT,
    metadata_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voice_monitor_reservation ON voice_monitor_events(reservation_id,id);

"""
for _table, _key in (("voice_sessions", "session_id"), ("voice_events", "id"), ("voice_monitor_events", "id")):
    VOICE_SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
BEGIN SELECT RAISE(ABORT,'Voice evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
BEGIN SELECT RAISE(ABORT,'Voice evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_replace BEFORE INSERT ON {_table}
WHEN EXISTS(SELECT 1 FROM {_table} WHERE {_key}=NEW.{_key})
BEGIN SELECT RAISE(ABORT,'Voice evidence is immutable'); END;
"""


class VoiceRepository:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def get_on(connection, session_id):
        row = connection.execute("SELECT * FROM voice_sessions WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["context"] = json.loads(result.pop("payload_json"))
        return result

    @staticmethod
    def latest_on(connection, session_id):
        row = connection.execute("SELECT status,explanation,event_time FROM voice_events WHERE session_id=? ORDER BY id DESC LIMIT 1",
                                 (session_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def event(connection, session_id, now, status, explanation):
        connection.execute("INSERT INTO voice_events(session_id,event_time,status,explanation) VALUES (?,?,?,?)",
                           (session_id, now, status, explanation))

    @staticmethod
    def insert_on(connection, record):
        connection.execute("INSERT INTO voice_sessions(session_id,snapshot_id,decision_id,created_at,expires_at,request_digest,provider,payload_json) VALUES (?,?,?,?,?,?,?,?)",
                           (record["session_id"], record["snapshot_id"], record["decision_id"], record["created_at"], record["expires_at"],
                            record["request_digest"], record["provider"], canonical_json(record["context"])))


    def monitor_event(self, session_id, reservation_id, now, status, *, remote_id=None, metadata=None):
        with self.database.connect() as connection:
            connection.execute("INSERT INTO voice_monitor_events(session_id,reservation_id,event_time,status,remote_id,metadata_json) VALUES (?,?,?,?,?,?)",
                               (session_id, reservation_id, now, status, remote_id, canonical_json(metadata or {})))

    def unfinished_monitors(self, *, include_closed=False):
        with self.database.connect() as connection:
            return [{**dict(row), "remote_id": row["saved_remote_id"]} for row in connection.execute("""
                SELECT e.*, (SELECT remote_id FROM voice_monitor_events r
                    WHERE r.reservation_id=e.reservation_id AND r.remote_id IS NOT NULL ORDER BY r.id DESC LIMIT 1) AS saved_remote_id
                FROM voice_monitor_events e WHERE e.id=(
                    SELECT MAX(last.id) FROM voice_monitor_events last WHERE last.reservation_id=e.reservation_id)
                AND (? OR e.status != 'closed')
            """, (include_closed,))]
