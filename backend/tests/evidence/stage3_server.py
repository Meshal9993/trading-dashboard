"""Isolated analyst/reviewer browser fixtures; never deploy this entry point."""
import base64
import copy
import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

from backend.app.db.database import Database
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import DeterministicMockProvider, ProviderUnavailable
from backend.app.services.review_provider import MockReviewerProvider

START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
CLOSES = [13, 10, 7, 13, 19]


def quote(minute, price, second=5):
    return {"id": "AAPL", "time": int((START + timedelta(minutes=minute, seconds=second)).timestamp() * 1000),
            "price": price, "day_volume": str(100 + minute * 10 + (5 if second == 5 else 0)),
            "exchange": "NMS", "fixture": "Constructed Stage 3 offline review evidence"}


def seed(path):
    with path.open("xb"):
        pass
    database = Database(path)
    database.initialize()
    raw = RawObservationRepository(database)
    for minute, price in enumerate(CLOSES):
        raw.record(quote(minute, price + (1 if minute % 2 else -1), second=2),
                   START + timedelta(minutes=minute, seconds=3))
        raw.record(quote(minute, price), START + timedelta(minutes=minute + 1))
    print("Seeded ten constructed observations for isolated Stage 3 review checks.")


def evidence_app():
    database = Path(os.environ["PAPER_EVIDENCE_DATABASE"]).resolve(strict=True)
    if database != Path(os.environ["DATABASE_PATH"]).resolve(strict=True):
        raise RuntimeError("Stage 3 requires matching explicit disposable database paths")
    token = os.environ["SMOKE_RUN_TOKEN"]
    if not token:
        raise RuntimeError("Stage 3 requires a run token")
    state = {"mode": "normal", "analyst_calls": 0, "reviewer_calls": []}
    now = START + timedelta(minutes=5, seconds=10)

    class ControlledAnalyst(DeterministicMockProvider):
        name = "mock-controlled-analyst"

        async def decide(self, snapshot):
            state["analyst_calls"] += 1
            if state["mode"] == "unsafe":
                return {"action": "BUY", "quantity": 100,
                        "explanation": "Constructed unaffordable analyst proposal for Python rejection verification."}
            return await super().decide(snapshot)

    class ControlledReviewer(MockReviewerProvider):
        name = "mock-controlled-reviewer"

        async def review(self, context):
            image = context["evidence"].get("image_data_url")
            state["reviewer_calls"].append({
                "decision_id": context["analyst"]["decision_id"],
                "snapshot_id": context["snapshot"]["snapshot_id"],
                "snapshot_close": context["snapshot"]["candle"]["close"],
                "quantity": context["analyst"]["quantity"],
                "png_sha256": hashlib.sha256(base64.b64decode(image.split(",")[1])).hexdigest() if image else None,
            })
            if state["mode"] == "unavailable":
                raise ProviderUnavailable("Constructed reviewer outage")
            reply = await super().review(copy.deepcopy(context))
            if state["mode"] == "veto":
                reply.update(verdict="REJECT", reason_code="insufficient_evidence",
                             explanation="Controlled independent reviewer veto of the fixture proposal.")
            elif state["mode"] == "unsafe":
                reply.update(verdict="APPROVE", reason_code="supported",
                             explanation="Controlled reviewer approval of an unsafe fixture; Python must reject it.")
            elif state["mode"] == "malformed":
                reply.update(verdict="APPROVE", reason_code="unsupported_signal")
            return reply

    app = create_app(database, feed_enabled=False, stream_enabled=False, stream_clock=lambda: now,
                     decision_provider=ControlledAnalyst(), reviewer_provider=ControlledReviewer())

    @app.get("/health/smoke-ready")
    async def ready():
        return {"token": token}

    @app.post("/test/stage3/mode/{mode}")
    async def choose_mode(mode: str):
        if mode not in ("normal", "veto", "unsafe", "unavailable", "malformed"):
            raise HTTPException(422, detail="Unsupported offline review scenario")
        state["mode"] = mode
        return {"constructed_review_mode": mode}

    @app.get("/test/stage3/stats")
    async def stats():
        return copy.deepcopy(state)

    @app.post("/test/stage3/revise")
    async def revise():
        raw = RawObservationRepository(app.state.database)
        old = raw.arrivals()[9]
        if len(raw.arrivals()) != 10:
            raise HTTPException(409, detail="Revision fixture already delivered")
        recorded = raw.record(quote(4, 1), now, correction_of=old["observation_id"],
                              correction_evidence="Constructed late correction after the frozen review")
        app.state.live_feed.signal()
        return {"arrival_sequence": recorded.arrival_sequence}

    return app


if __name__ == "__main__":
    seed(Path(sys.argv[1]))
else:
    app = evidence_app()
