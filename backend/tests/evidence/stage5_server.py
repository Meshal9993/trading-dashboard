"""Disposable, offline voice lifecycle controls; never deploy this entry point."""
import copy
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

from backend.app.db.database import Database
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import DeterministicMockProvider
from backend.app.services.review_provider import MockReviewerProvider
from backend.tests.evidence.stage5_database import ledger_fingerprints

START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
NOW = START + timedelta(minutes=5, seconds=10)


def seed(path):
    with path.open("xb"):
        pass
    database = Database(path)
    database.initialize()
    raw = RawObservationRepository(database)
    for minute, price in enumerate((13, 10, 7, 13, 19)):
        for second, value in ((2, price + (1 if minute % 2 else -1)), (5, price)):
            payload = {"id": "AAPL", "time": int((START + timedelta(minutes=minute, seconds=second)).timestamp() * 1000),
                       "price": value, "day_volume": str(100 + minute * 10 + (5 if second == 5 else 0)),
                       "exchange": "NMS", "fixture": "Constructed Stage 5 offline voice evidence"}
            receipt = START + (timedelta(minutes=minute, seconds=3) if second == 2 else timedelta(minutes=minute + 1))
            raw.record(payload, receipt)
    print("Seeded ten constructed observations for an isolated offline voice workflow.")


def evidence_app():
    database = Path(os.environ["PAPER_EVIDENCE_DATABASE"]).resolve(strict=True)
    if database != Path(os.environ["DATABASE_PATH"]).resolve(strict=True):
        raise RuntimeError("Stage 5 requires matching explicit disposable database paths")
    token = os.environ["SMOKE_RUN_TOKEN"]
    if not token:
        raise RuntimeError("Stage 5 requires a smoke-run token")
    state = {"mode": "mock", "provider_calls": [], "baseline_saved": False}

    class ControlledVoice:
        # This deliberately uses the enabled provider's public label while the
        # implementation is a local injected double with no network client.
        name = "mock"
        model = "offline-voice-v1"
        live_enabled = False
        timeout_seconds = 5

        async def create(self, sdp, context):
            facts = context.get("verified_facts", {})
            state["provider_calls"].append({
                "mode": state["mode"], "received_offer": bool(sdp),
                "snapshot_id": context.get("snapshot_id") or facts.get("snapshot", {}).get("snapshot_id"),
                "context": copy.deepcopy(context),
            })
            if state["mode"] == "unavailable":
                raise RuntimeError("Constructed offline voice connection failure")
            if self.name == "mock":
                return {"session": {"id": None}, "transport": {"type": "mock", "sdp": None}}
            return {"session": {"id": f"live_offline_fixture_{len(state['provider_calls'])}"},
                    "transport": {"type": "webrtc", "sdp": "v=0\r\ns=Offline injected WebRTC answer\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"}}

    voice = ControlledVoice()
    app = create_app(database, feed_enabled=False, stream_enabled=False, stream_clock=lambda: NOW,
                     decision_provider=DeterministicMockProvider(), reviewer_provider=MockReviewerProvider(),
                     voice_provider=voice)

    @app.get("/health/smoke-ready")
    async def ready():
        return {"token": token}

    @app.post("/test/stage5/mode/{mode}")
    async def choose_mode(mode: str):
        if mode not in ("mock", "webrtc", "unavailable"):
            raise HTTPException(422, detail="Unsupported offline voice scenario")
        state["mode"] = mode
        voice.name = "mock" if mode == "mock" else "openai"
        voice.model = "offline-voice-v1" if mode == "mock" else "gpt-live-1.1"
        voice.live_enabled = mode != "mock"
        return {"constructed_voice_mode": mode, "real_provider_used": False}

    @app.get("/test/stage5/stats")
    async def stats():
        return copy.deepcopy(state)

    @app.post("/test/stage5/baseline")
    async def baseline():
        app.state.paper.mark_live()
        fingerprints = ledger_fingerprints(database)
        Path(str(database) + ".baseline.json").write_text(json.dumps(fingerprints, indent=2) + "\n")
        state["baseline_saved"] = True
        return {"protected_tables": fingerprints}

    @app.get("/test/stage5/unchanged")
    async def unchanged():
        if not state["baseline_saved"]:
            raise HTTPException(409, detail="Capture the protected-row baseline first")
        saved = json.loads(Path(str(database) + ".baseline.json").read_text())
        current = ledger_fingerprints(database)
        return {"unchanged": saved == current, "protected_tables": current}

    return app


if __name__ == "__main__":
    seed(Path(sys.argv[1]))
else:
    app = evidence_app()
