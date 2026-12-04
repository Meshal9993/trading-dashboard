"""Content-free, append-only accounting for explicitly authorized live checks.

Runs and attempts are immutable. Completion/recovery records append events, so
restart cannot reset an attempt allowance or discard unknown provider charges.
All admission decisions use a SQLite IMMEDIATE transaction.
"""

LIVE_VERIFICATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_verification_runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    budget_nanos INTEGER NOT NULL CHECK(typeof(budget_nanos)='integer' AND budget_nanos>0),
    max_nonvoice_attempts INTEGER NOT NULL CHECK(max_nonvoice_attempts=4),
    max_voice_attempts INTEGER NOT NULL CHECK(max_voice_attempts=1),
    max_voice_seconds INTEGER NOT NULL CHECK(max_voice_seconds=60)
);
CREATE TABLE IF NOT EXISTS live_verification_requests (
    request_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES live_verification_runs(run_id),
    created_at TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('analyst','decision','reviewer','text','chat','vision','voice')),
    model TEXT NOT NULL CHECK(model IN ('gpt-6-luna','gpt-live-1.1')),
    kind TEXT NOT NULL CHECK(kind IN ('nonvoice','voice')),
    input_bound INTEGER NOT NULL CHECK(typeof(input_bound)='integer' AND input_bound BETWEEN 1 AND 131072),
    output_limit INTEGER NOT NULL CHECK(typeof(output_limit)='integer' AND output_limit BETWEEN 1 AND 256),
    reserved_nanos INTEGER NOT NULL CHECK(typeof(reserved_nanos)='integer' AND reserved_nanos>0),
    voice_deadline_at TEXT,
    CHECK((kind='voice' AND role='voice' AND model='gpt-live-1.1' AND voice_deadline_at IS NOT NULL)
       OR (kind='nonvoice' AND role!='voice' AND model='gpt-6-luna' AND voice_deadline_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_live_verification_run ON live_verification_requests(run_id,created_at);
CREATE TABLE IF NOT EXISTS live_verification_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL REFERENCES live_verification_requests(request_id),
    event_time TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'reserved','succeeded','failed','invalid_output','timeout','cancelled','uncertain',
        'recovered_uncertain','closed','rejected')),
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    usage_known INTEGER NOT NULL CHECK(usage_known IN (0,1)),
    input_tokens INTEGER CHECK(input_tokens IS NULL OR (typeof(input_tokens)='integer' AND input_tokens>=0)),
    output_tokens INTEGER CHECK(output_tokens IS NULL OR (typeof(output_tokens)='integer' AND output_tokens>=0)),
    cached_input_tokens INTEGER CHECK(cached_input_tokens IS NULL OR (typeof(cached_input_tokens)='integer' AND cached_input_tokens>=0)),
    voice_usage_json TEXT NOT NULL DEFAULT '{}',
    charged_nanos INTEGER NOT NULL CHECK(typeof(charged_nanos)='integer' AND charged_nanos>=0),
    cost_basis TEXT NOT NULL CHECK(cost_basis IN ('reservation','conservative_decisions_estimate','reported_voice_estimate')),
    server_confirmed INTEGER NOT NULL CHECK(server_confirmed IN (0,1)),
    CHECK(cached_input_tokens IS NULL OR cached_input_tokens<=input_tokens),
    CHECK((usage_known=0 AND input_tokens IS NULL AND output_tokens IS NULL AND cached_input_tokens IS NULL)
       OR (usage_known=1 AND input_tokens IS NOT NULL AND output_tokens IS NOT NULL AND cached_input_tokens IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_live_verification_events_request ON live_verification_events(request_id,id);
CREATE VIEW IF NOT EXISTS current_live_verification_requests AS
SELECT r.*, e.id AS event_id,e.event_time,e.status,e.active,e.usage_known,
       e.input_tokens,e.output_tokens,e.cached_input_tokens,e.voice_usage_json,e.charged_nanos,e.cost_basis,e.server_confirmed
FROM live_verification_requests r JOIN live_verification_events e ON e.request_id=r.request_id
WHERE e.id=(SELECT max(latest.id) FROM live_verification_events latest WHERE latest.request_id=r.request_id);
"""
for _table, _key in (("live_verification_runs", "run_id"), ("live_verification_requests", "request_id"),
                     ("live_verification_events", "id")):
    LIVE_VERIFICATION_SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
BEGIN SELECT RAISE(ABORT,'Live verification accounting is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
BEGIN SELECT RAISE(ABORT,'Live verification accounting is immutable'); END;
CREATE TRIGGER IF NOT EXISTS {_table}_no_replace BEFORE INSERT ON {_table}
WHEN EXISTS(SELECT 1 FROM {_table} WHERE {_key}=NEW.{_key})
BEGIN SELECT RAISE(ABORT,'Live verification accounting is immutable'); END;
"""


class LiveVerificationRepository:
    """Small SQL primitives; the service owns validation and admission policy."""

    def __init__(self, database):
        self.database = database

    def initialize(self):
        with self.database.connect() as connection:
            connection.executescript(LIVE_VERIFICATION_SCHEMA)

    @staticmethod
    def current_on(connection, request_id):
        return connection.execute(
            "SELECT * FROM current_live_verification_requests WHERE request_id=?", (request_id,)
        ).fetchone()

    @staticmethod
    def requests_on(connection, run_id):
        return connection.execute(
            "SELECT * FROM current_live_verification_requests WHERE run_id=? ORDER BY created_at,request_id", (run_id,)
        ).fetchall()

    @staticmethod
    def event_on(connection, request_id, now, status, active, charged_nanos,
                 usage=None, cost_basis="reservation", server_confirmed=False, voice_usage=None):
        import json
        connection.execute(
            """INSERT INTO live_verification_events
               (request_id,event_time,status,active,usage_known,input_tokens,output_tokens,cached_input_tokens,
                voice_usage_json,charged_nanos,cost_basis,server_confirmed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (request_id, now, status, int(active), int(usage is not None),
             usage["input_tokens"] if usage else None, usage["output_tokens"] if usage else None,
             usage["cached_input_tokens"] if usage else None,
             json.dumps(voice_usage or {}, sort_keys=True, separators=(",", ":"), allow_nan=False),
             charged_nanos, cost_basis, int(server_confirmed)),
        )
