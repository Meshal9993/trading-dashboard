"""Compare the offline voice browser's final ledger with its saved baseline."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path


# Voice may add its own audit rows; every market, trading and prior-stage record
# below must remain byte-for-byte equivalent at the SQL-value level.
PROTECTED_TABLES = (
    "market_observations", "raw_observations", "observation_arrivals",
    "paper_accounts", "paper_orders", "paper_fills", "paper_pnl_history",
    "decision_snapshots", "ai_decisions", "decision_review_claims", "decision_reviews",
    "bot_runs", "bot_start_requests", "bot_steps", "bot_order_links", "bot_events",
)


def ledger_fingerprints(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("BEGIN")
        result = {}
        for table in PROTECTED_TABLES:
            rows = [list(row) for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
            rendered = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            result[table] = {"rows": len(rows), "sha256": hashlib.sha256(rendered.encode()).hexdigest()}
        return result
    finally:
        connection.close()


def verify(path, output):
    baseline = json.loads(Path(str(path) + ".baseline.json").read_text())
    current = ledger_fingerprints(path)
    assert current == baseline, "Read-only voice changed market, trading, bot or saved decision records"
    assert current["observation_arrivals"]["rows"] == 10
    assert current["raw_observations"]["rows"] == 10
    assert current["paper_orders"]["rows"] == current["paper_fills"]["rows"] == 0
    assert current["ai_decisions"]["rows"] == current["decision_reviews"]["rows"] == 1
    assert current["decision_snapshots"]["rows"] == 2
    browser = json.loads((output.parent / "browser-results.json").read_text())
    assert browser["result"] == "PASS"
    assert browser["protected_sql_rows_unchanged"] is True
    assert browser["real_microphone_or_provider_used"] is False
    result = {"result": "PASS", "protected_tables_unchanged": current,
              "raw_observations": 10, "arrival_events": 10, "orders": 0, "fills": 0,
              "saved_analyst_records": 1, "saved_reviewer_records": 1,
              "pnl_rows_unchanged": True, "bot_rows_unchanged": True,
              "verification_kind": "Offline deterministic fixture; browser microphone/WebRTC doubles, no real audio"}
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
