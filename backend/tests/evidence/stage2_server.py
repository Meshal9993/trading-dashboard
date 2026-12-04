"""Disposable Stage 2 browser fixture. Never deploy this test-only entry point."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

from backend.app.db.database import Database
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import ProviderUnavailable
from backend.app.services.interaction_providers import MockVisionProvider

START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
CLOSES = [13, 10, 7, 13, 19]


def quote(minute, price, second=5):
    return {"id": "AAPL", "time": int((START + timedelta(minutes=minute, seconds=second)).timestamp() * 1000),
            "price": price, "day_volume": str(100 + minute * 10 + (5 if second == 5 else 0)), "exchange": "NMS",
            "fixture": "Constructed Stage 2 offline browser evidence"}


def seed(path):
    with path.open("xb"):
        pass
    database = Database(path)
    database.initialize()
    raw = RawObservationRepository(database)
    for minute, price in enumerate(CLOSES):
        # Preserve the hand-calculated closes while producing visible up/down
        # candle bodies and cumulative-volume deltas in the actual PNG.
        raw.record(quote(minute, price + (1 if minute % 2 else -1), second=2),
                   START + timedelta(minutes=minute, seconds=3))
        raw.record(quote(minute, price), START + timedelta(minutes=minute + 1))
    print("Seeded ten constructed Stage 2 observations in a disposable database.")


def evidence_app():
    database = Path(os.environ["PAPER_EVIDENCE_DATABASE"]).resolve(strict=True)
    if database != Path(os.environ["DATABASE_PATH"]).resolve(strict=True):
        raise RuntimeError("Stage 2 fixture requires matching isolated database paths")
    token = os.environ["SMOKE_RUN_TOKEN"]
    if not token:
        raise RuntimeError("Stage 2 fixture requires a run token")
    now = [START + timedelta(minutes=5, seconds=10)]

    class ControlledVision(MockVisionProvider):
        fail = False

        async def analyze(self, *args, **kwargs):
            if self.fail:
                raise ProviderUnavailable("Constructed offline vision outage")
            return await super().analyze(*args, **kwargs)

    vision = ControlledVision()
    app = create_app(database, feed_enabled=False, stream_enabled=False,
                     stream_clock=lambda: now[0], vision_provider=vision)

    @app.get("/health/smoke-ready")
    async def ready():
        return {"token": token}

    @app.post("/test/stage2/future")
    async def future():
        if now[0] != START + timedelta(minutes=5, seconds=10):
            raise HTTPException(409, detail="Future fixture event already delivered")
        now[0] = START + timedelta(minutes=6, seconds=10)
        record = RawObservationRepository(app.state.database).record(
            quote(5, 999), START + timedelta(minutes=5, seconds=15))
        app.state.live_feed.signal()
        return {"arrival_sequence": record.arrival_sequence}

    @app.post("/test/stage2/vision-failure")
    async def unavailable():
        vision.fail = True
        return {"mock_vision_unavailable": True}

    return app


if __name__ == "__main__":
    seed(Path(sys.argv[1]))
else:
    app = evidence_app()
