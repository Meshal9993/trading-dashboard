"""Compare real browser review outcomes with its disposable SQLite ledger."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path


def verify(path, output):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN")
        assert connection.execute("SELECT count(*) FROM decision_review_claims").fetchone()[0] == 5
        reviews = [json.loads(row[0]) for row in connection.execute("SELECT payload_json FROM decision_reviews ORDER BY rowid")]
        assert len(reviews) == 5
        expected = ["approved", "rejected", "rejected", "provider_unavailable", "invalid_output"]
        assert [item["status"] for item in reviews] == expected
        assert reviews[0]["reviewer"]["response"]["verdict"] == "APPROVE"
        assert reviews[0]["python_validation"]["valid"] is True
        assert reviews[1]["reviewer"]["response"]["verdict"] == "REJECT"
        assert reviews[1]["python_validation"]["valid"] is True
        assert reviews[2]["reviewer"]["response"]["verdict"] == "APPROVE"
        assert reviews[2]["python_validation"]["valid"] is False
        assert any("cash" in error.lower() for error in reviews[2]["python_validation"]["errors"])
        assert reviews[2]["analyst"]["quantity"] == 100
        assert all(item["read_only"] and not item["execution_eligible"] for item in reviews)
        analyst = [tuple(row) for row in connection.execute("SELECT status,action,quantity FROM ai_decisions ORDER BY rowid")]
        assert analyst == [("valid", "BUY", 1), ("valid", "BUY", 1), ("invalid_decision", "BUY", 100),
                           ("valid", "BUY", 1), ("valid", "BUY", 1)]
        snapshots = connection.execute("SELECT payload_json FROM decision_snapshots").fetchall()
        assert len(snapshots) == 1
        snapshot = json.loads(snapshots[0][0])
        assert snapshot["candle"]["close"] == 19 and len(snapshot["observations"]) == 10
        assert connection.execute("SELECT count(*) FROM observation_arrivals").fetchone()[0] == 11
        assert connection.execute("SELECT count(*) FROM observation_arrivals WHERE disposition='revision'").fetchone()[0] == 1
        image_row = connection.execute("SELECT image_png,payload_json FROM ai_vision_analyses").fetchone()
        image, vision = bytes(image_row[0]), json.loads(image_row[1])
        assert image == (output.parent / "reviewed-chart.png").read_bytes()
        sha = hashlib.sha256(image).hexdigest()
        assert sha == vision["image_sha256"]
        assert all(item["evidence"]["image_sha256"] == sha for item in reviews)
        for table in ("paper_orders", "paper_fills", "paper_pnl_history"):
            assert connection.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        assert tuple(connection.execute("SELECT cash_micros,shares FROM paper_accounts WHERE id='live'").fetchone()) == (1_000_000_000, 0)
        result = {"result": "PASS", "canonical_review_claims": 5, "completed_reviews": 5,
                  "review_statuses": expected, "unsafe_reviewer_verdict": "APPROVE", "unsafe_python_valid": False,
                  "frozen_close_after_later_revision": 19, "frozen_observations": 10, "arrival_count_after_revision": 11,
                  "same_png_in_vision_and_reviews": True, "png_sha256": sha,
                  "orders": 0, "fills": 0, "pnl_entries": 0, "cash_micros": 1_000_000_000, "shares": 0}
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
