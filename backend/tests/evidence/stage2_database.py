"""Read-only SQLite verification of actual Stage 2 browser results."""
import base64
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

from backend.app.services.png_evidence import validate_png


def verify(path, output):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN")
        snapshots = connection.execute("SELECT payload_json FROM decision_snapshots").fetchall()
        assert len(snapshots) == 1
        snapshot = json.loads(snapshots[0][0])
        assert len(snapshot["candles"]) == 5 and snapshot["candle"]["close"] == 19
        assert snapshot["sma"]["short"] == 16 and snapshot["sma"]["long"] == 13
        assert len(snapshot["observations"]) == 10
        assert connection.execute("SELECT count(*) FROM raw_observations").fetchone()[0] == 11
        assert connection.execute("SELECT count(*) FROM observation_arrivals").fetchone()[0] == 11
        decisions = connection.execute("SELECT status,action FROM ai_decisions").fetchall()
        assert [tuple(row) for row in decisions] == [("valid", "BUY")]
        vision = connection.execute("SELECT payload_json,image_png FROM ai_vision_analyses ORDER BY rowid").fetchall()
        assert [json.loads(row[0])["status"] for row in vision] == ["valid", "provider_unavailable"]
        first = json.loads(vision[0][0])
        image = bytes(vision[0][1])
        assert hashlib.sha256(image).hexdigest() == first["image_sha256"]
        decoded, metadata, dimensions = validate_png("data:image/png;base64," + base64.b64encode(image).decode())
        assert decoded == image
        assert metadata["snapshot_id"] == snapshot["snapshot_id"]
        assert metadata["as_of"] == snapshot["as_of"]
        assert metadata["candle_timestamp"] == snapshot["candle"]["timestamp"]
        assert image == (output.parent / "frozen-chart.png").read_bytes()
        chats = [json.loads(row[0]) for row in connection.execute("SELECT payload_json FROM ai_chat_messages ORDER BY rowid")]
        assert len(chats) == 5 and all(row["status"] == "valid" for row in chats)
        assert all(row["snapshot_id"] == snapshot["snapshot_id"] for row in chats)
        assert "cannot place trades" in chats[-1]["grounded_answer"]
        for table in ("paper_orders", "paper_fills", "paper_pnl_history"):
            assert connection.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        account = connection.execute("SELECT cash_micros,shares FROM paper_accounts WHERE id='live'").fetchone()
        assert tuple(account) == (1_000_000_000, 0)
        result = {"result": "PASS", "snapshot_candles": 5, "raw_arrivals_after_later_quote": 11,
                  "valid_decisions": 1, "vision_statuses": ["valid", "provider_unavailable"],
                  "chat_messages": len(chats), "png_sha256": first["image_sha256"], "png_dimensions": dimensions,
                  "png_metadata_matches_snapshot": True, "browser_png_matches_sqlite_blob": True,
                  "orders": 0, "fills": 0, "pnl_entries": 0, "cash_micros": account[0], "shares": account[1]}
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
