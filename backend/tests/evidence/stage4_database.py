"""Read-only SQL comparison for the Stage 4 automatic-paper-trading workflow."""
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
        account = connection.execute("SELECT cash_micros,shares FROM paper_accounts WHERE id='live'").fetchone()
        assert tuple(account) == (1_025_000_000, 0)
        fills = [tuple(row) for row in connection.execute(
            "SELECT o.side,f.quantity,f.price_micros FROM paper_fills f JOIN paper_orders o ON o.id=f.order_id ORDER BY f.order_id")]
        assert fills == [("buy", 4, 100_000_000), ("sell", 1, 110_000_000), ("sell", 3, 105_000_000)]
        orders = [tuple(row) for row in connection.execute("SELECT side,quantity,status FROM paper_orders ORDER BY id")]
        assert orders == [("buy",4,"filled"),("sell",1,"filled"),("sell",3,"filled"),("buy",4,"rejected")]
        pnl = connection.execute("SELECT * FROM paper_pnl_history ORDER BY id DESC LIMIT 1").fetchone()
        assert (pnl["realized_micros"],pnl["unrealized_micros"],pnl["total_micros"]) == ("25000000","0","25000000")
        assert connection.execute("SELECT 1 FROM paper_pnl_history WHERE total_micros='-5000000'").fetchone()
        runs = connection.execute("SELECT * FROM bot_runs ORDER BY rowid").fetchall()
        assert len(runs) == 3 and all(row["state"] == "stopped" for row in runs)
        steps = [dict(row) for row in connection.execute("SELECT * FROM bot_steps ORDER BY candle_timestamp")]
        assert len(steps) == 11
        unique = {(row["account_id"],row["strategy"],row["symbol"],row["timeframe"],row["candle_timestamp"]) for row in steps}
        assert len(unique) == len(steps)
        assert sum(row["state"] == "filled" for row in steps) == 3
        assert not any(row["state"] in ("awaiting_image","analyzing","order_pending") for row in steps)
        assert len(connection.execute("SELECT * FROM bot_order_links").fetchall()) == 4
        links = connection.execute("SELECT * FROM bot_order_links ORDER BY order_id").fetchall()
        for link in links:
            analyst = connection.execute("SELECT snapshot_id,status,action FROM ai_decisions WHERE decision_id=?",(link["decision_id"],)).fetchone()
            reviewed = json.loads(connection.execute("SELECT payload_json FROM decision_reviews WHERE review_id=?",(link["review_id"],)).fetchone()[0])
            assert analyst["snapshot_id"] == link["snapshot_id"] and analyst["status"] == "valid"
            assert reviewed["status"] == "approved" and reviewed["python_validation"]["valid"] is True
        first = steps[0]
        image_row = connection.execute("SELECT image_png,payload_json FROM ai_vision_analyses WHERE analysis_id=?",(first["vision_id"],)).fetchone()
        image = bytes(image_row[0]); vision = json.loads(image_row[1])
        assert image == (output.parent/"bot-upward-chart.png").read_bytes()
        assert hashlib.sha256(image).hexdigest() == vision["image_sha256"]
        events = [dict(row) for row in connection.execute("SELECT * FROM bot_events ORDER BY id")]
        for link in links:
            outcomes = [row for row in events if row["step_id"] == link["step_id"] and row["kind"] in ("filled","skipped")]
            assert len(outcomes) == 1
            event = json.loads(outcomes[0]["payload_json"])
            assert event["order_id"] == link["order_id"] and event["decision_id"] == link["decision_id"]
            assert event["review_id"] == link["review_id"] and "account" in event
        result = {"result":"PASS","final_cash_micros":account[0],"shares":account[1],"fills":fills,
                  "realized_micros":25_000_000,"unrealized_micros":0,"total_micros":25_000_000,
                  "orders":4,"filled_orders":3,"stopped_pending_orders":1,"runs":3,"all_runs_stopped":True,
                  "unique_candle_steps":len(unique),"same_upward_png_as_sqlite":True,"event_count":len(events),
                  "atomic_outcomes_link_decisions_reviews_and_account":True}
        output.write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result,indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    verify(Path(sys.argv[1]),Path(sys.argv[2]))
