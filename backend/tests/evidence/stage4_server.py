"""Offline bot workflow controls for a disposable database, never production."""
import asyncio
import copy
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

from backend.app.db.database import Database
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import DeterministicMockProvider
from backend.app.services.interaction_providers import MockVisionProvider
from backend.app.services.review_provider import MockReviewerProvider

START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
EVENTS = {
    "up-signal": ("bar", 2, 100), "buy-fill": ("quote", 3, 100),
    "value110": ("bar", 3, 110), "down-signal": ("bar", 4, 100),
    "partial-fill": ("quote", 5, 110), "value95": ("bar", 5, 95),
    "recross-hold": ("bar", 6, 120), "close-signal": ("bar", 7, 105),
    "close-fill": ("quote", 8, 105), "veto-signal": ("bar", 8, 115),
    "flat-down": ("bar", 9, 90), "pending-buy": ("bar", 10, 100),
    "after-stop-price": ("quote", 11, 100), "flat-down-again": ("bar", 11, 90),
    "blocked-buy": ("bar", 12, 100), "after-second-stop-price": ("quote", 13, 100),
    "stopped-candle": ("bar", 13, 110),
}


def quote(minute, price, second=50):
    return {"id": "AAPL", "time": int((START + timedelta(minutes=minute, seconds=second)).timestamp() * 1000),
            "price": price, "day_volume": str(10_000 + minute * 100 + second), "exchange": "NMS",
            "fixture": "Constructed Stage 4 simulated bot browser evidence"}


def seed(path):
    with path.open("xb"):
        pass
    database = Database(path)
    database.initialize()
    raw = RawObservationRepository(database)
    for minute, price in enumerate((100, 99)):
        raw.record(quote(minute, price), START + timedelta(minutes=minute, seconds=51))
    print("Seeded two warm-up observations in an isolated Stage 4 database.")


def evidence_app():
    database = Path(os.environ["PAPER_EVIDENCE_DATABASE"]).resolve(strict=True)
    if database != Path(os.environ["DATABASE_PATH"]).resolve(strict=True):
        raise RuntimeError("Stage 4 requires matching explicit disposable database paths")
    token = os.environ["SMOKE_RUN_TOKEN"]
    if not token:
        raise RuntimeError("Stage 4 requires a smoke-run token")
    now = [START + timedelta(minutes=2)]
    state = {"analyst_calls": [], "reviewer_calls": [], "vision_calls": [], "blocked_analyst": False,
             "delivered_events": []}
    release = asyncio.Event()
    lock = asyncio.Lock()

    def minute(snapshot):
        return int((datetime.fromisoformat(snapshot["candle"]["timestamp"].replace("Z", "+00:00")) - START).total_seconds() / 60)

    class ControlledAnalyst(DeterministicMockProvider):
        name = "mock-bot-analyst"

        async def decide(self, snapshot):
            item = minute(snapshot)
            state["analyst_calls"].append({"minute": item, "snapshot_id": snapshot["snapshot_id"]})
            if item == 6:
                return {"action": "HOLD", "quantity": 0, "explanation": "Controlled HOLD during the intermediate upward crossover."}
            if item == 12:
                state["blocked_analyst"] = True
                try:
                    await release.wait()
                finally:
                    state["blocked_analyst"] = False
            return await super().decide(snapshot)

    class ControlledVision(MockVisionProvider):
        name = "mock-bot-vision"

        async def analyze(self, snapshot, image_data_url):
            state["vision_calls"].append({"minute": minute(snapshot), "snapshot_id": snapshot["snapshot_id"]})
            reply = await super().analyze(snapshot, image_data_url)
            if minute(snapshot) == 6:
                reply.update(action="HOLD", interpretation="Controlled matching HOLD image response; no live vision inference.")
            return reply

    class ControlledReviewer(MockReviewerProvider):
        name = "mock-bot-reviewer"

        async def review(self, context):
            state["reviewer_calls"].append({"minute": minute(context["snapshot"]),
                                             "decision_id": context["analyst"]["decision_id"]})
            reply = await super().review(context)
            if minute(context["snapshot"]) == 8:
                reply.update(verdict="REJECT", reason_code="insufficient_evidence",
                             explanation="Constructed independent veto; no simulated order should be placed.")
            return reply

    app = create_app(database, feed_enabled=False, stream_enabled=False, stream_clock=lambda: now[0],
                     decision_provider=ControlledAnalyst(), vision_provider=ControlledVision(),
                     reviewer_provider=ControlledReviewer())

    @app.get("/health/smoke-ready")
    async def ready():
        return {"token": token}

    @app.get("/test/stage4/stats")
    async def stats():
        return copy.deepcopy(state)

    @app.post("/test/stage4/release-analyst")
    async def release_analyst():
        release.set()
        return {"controlled_analyst_released": True}

    @app.post("/test/stage4/event/{name}")
    async def deliver(name: str):
        async with lock:
            expected = list(EVENTS)[len(state["delivered_events"])] if len(state["delivered_events"]) < len(EVENTS) else None
            if name != expected:
                raise HTTPException(409, detail="Deliver the next offline fixture event")
            kind, item, price = EVENTS[name]
            second = 50 if kind == "bar" else 2
            now[0] = START + timedelta(minutes=item, seconds=second + (1 if kind == "bar" else 0))
            recorded = await app.state.live_feed.accept(quote(item, price, second))
            if kind == "bar":
                now[0] = START + timedelta(minutes=item + 1)
                await asyncio.to_thread(app.state.paper.mark_live)
                app.state.live_feed.signal()
            state["delivered_events"].append(name)
            return {"fixture_event": name, "constructed_price": price,
                    "arrival_sequence": recorded.arrival_sequence, "clock": now[0].isoformat()}

    return app


if __name__ == "__main__":
    seed(Path(sys.argv[1]))
else:
    app = evidence_app()
