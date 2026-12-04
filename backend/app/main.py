"""FastAPI entry point. Run from the repository root with one worker."""
import asyncio
import os
import sqlite3
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional, Union
from uuid import UUID

import httpx
import anyio
from fastapi import Query, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from backend.app.db.database import Database
from backend.app.db.decisions import DecisionRepository
from backend.app.db.ai_interactions import InteractionRepository
from backend.app.db.reviews import ReviewRepository
from backend.app.db.bot import BotRepository
from backend.app.db.voice import VoiceRepository
from backend.app.db.observations import ObservationRepository
from backend.app.db.paper import PaperRepository
from backend.app.db.raw_observations import RawObservationRepository
from backend.app.schemas.backtest import BacktestRequest
from backend.app.schemas.paper import PaperOrderRequest
from backend.app.schemas.decision import DecisionRequest, SnapshotRequest
from backend.app.schemas.ai_interaction import ChatRequest, VisionRequest
from backend.app.schemas.review import ReviewRequest
from backend.app.schemas.bot import BotStartRequest, BotAnalyzeRequest, BotCaptureFailureRequest
from backend.app.schemas.voice import VoiceSessionRequest, VoiceQuestionRequest
from backend.app.services.voice import VoiceFailure, VoiceService
from backend.app.services.voice_provider import voice_provider_from_environment
from backend.app.services.interaction_providers import interaction_provider
from backend.app.services.live_verification import LiveVerificationGuard
from backend.app.services.ai_interactions import InteractionFailure, InteractionService
from backend.app.services.decision_provider import provider_from_environment
from backend.app.services.decisions import DecisionFailure, DecisionService
from backend.app.services.reviews import ReviewFailure, ReviewService
from backend.app.services.review_provider import reviewer_from_environment
from backend.app.services.bot import BotFailure, BotService
from backend.app.services.backtest import run_backtest
from backend.app.services.paper import PaperAccountMissing, PaperConflict, PaperTrading
from backend.app.services.replay import ReplayService
from backend.app.services.history import HistoryService
from backend.app.services.live_feed import LiveCandleFeed, YahooQuoteConnection, utc_now
from backend.app.services.feed import MarketFeed
from backend.app.services.sma import sma_periods, with_sma
from backend.app.services.yahoo import SOURCE, YahooChartClient

DEFAULT_DATABASE_PATH = Path(__file__).resolve().parents[1] / "data" / "market.sqlite3"
logger = logging.getLogger(__name__)


def create_app(database_path: Optional[Path] = None, provider=None,
               feed_enabled: Optional[bool] = None, poll_seconds: Optional[float] = None,
               stream_enabled: Optional[bool] = None, stream_factory=None, stream_clock=utc_now,
               decision_provider=None, text_provider=None, vision_provider=None, reviewer_provider=None,
               voice_provider=None, live_verification_guard=None, provider_client=None) -> FastAPI:
    database = Database(database_path if database_path is not None else Path(
        os.environ.get("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))
    ))
    verification = live_verification_guard if live_verification_guard is not None else LiveVerificationGuard(
        database, stream_clock, enabled=os.environ.get("LIVE_VERIFICATION_ENABLED", "false").lower() == "true",
        run_id=os.environ.get("LIVE_VERIFICATION_RUN_ID"))
    if verification.enabled and database.path.resolve() == DEFAULT_DATABASE_PATH.resolve():
        raise ValueError("Live verification requires a separate SQLite database, not the saved workstation database")
    repository = ObservationRepository(database)
    paper = PaperTrading(PaperRepository(database), stream_clock)
    raw_repository = RawObservationRepository(database)
    history_service = HistoryService(raw_repository, repository)
    decisions = DecisionService(DecisionRepository(database), raw_repository, history_service, paper,
                                decision_provider if decision_provider is not None else provider_from_environment(guard=verification, client=provider_client),
                                stream_clock)
    interactions = InteractionService(InteractionRepository(database), DecisionRepository(database),
                                      stream_clock,
                                      text_provider=text_provider if text_provider is not None else interaction_provider("text", guard=verification, client=provider_client),
                                      vision_provider=vision_provider if vision_provider is not None else interaction_provider("vision", guard=verification, client=provider_client))
    reviews = ReviewService(ReviewRepository(database), decisions, InteractionRepository(database),
                            reviewer_provider if reviewer_provider is not None else reviewer_from_environment(guard=verification, client=provider_client), stream_clock)
    bot = BotService(BotRepository(database), decisions, interactions, reviews, paper, stream_clock, verification)
    voice = VoiceService(VoiceRepository(database), DecisionRepository(database), stream_clock,
                         voice_provider if voice_provider is not None else voice_provider_from_environment(guard=verification), live_guard=verification)
    enabled = feed_enabled if feed_enabled is not None else os.environ.get("YAHOO_FEED_ENABLED", "true").lower() == "true"
    interval = poll_seconds if poll_seconds is not None else float(os.environ.get("YAHOO_POLL_SECONDS", "30"))

    streaming = stream_enabled if stream_enabled is not None else os.environ.get("YAHOO_STREAM_ENABLED", "true").lower() == "true"
    if verification.enabled:
        enabled = streaming = False

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database.initialize()
        await asyncio.to_thread(verification.initialize)
        await asyncio.to_thread(verification.recover)
        await asyncio.to_thread(reviews.recover_incomplete)
        await asyncio.to_thread(bot.recover_incomplete)
        await asyncio.to_thread(voice.recover_incomplete)
        await voice.recover_remote()
        await asyncio.to_thread(paper.initialize_live)
        async with httpx.AsyncClient() as client:
            feed = MarketFeed(provider if provider is not None else YahooChartClient(client), repository, interval)
            app.state.feed = feed
            await feed.restore()
            feed.state = "starting" if enabled else "disabled"
            live = LiveCandleFeed(RawObservationRepository(database), history_service, feed,
                                 enabled=streaming, connection_factory=stream_factory or YahooQuoteConnection,
                                 clock=stream_clock, on_record=paper.observe_live)
            app.state.live_feed = live
            await live.restore()
            feed.on_change = live.signal
            task = asyncio.create_task(feed.run()) if enabled else None
            stream_task = asyncio.create_task(live.run()) if streaming else None
            valuation_task = asyncio.create_task(paper.run_valuations())
            bot_task = asyncio.create_task(bot.run())
            workers = (task, stream_task, valuation_task, bot_task)
            try:
                yield
            finally:
                try:
                    await voice.shutdown()
                except Exception:
                    logger.warning("Voice shutdown did not confirm all remote closures; verification remains fail-closed")
                try:
                    await asyncio.to_thread(bot.shutdown)
                    await asyncio.to_thread(voice.recover_incomplete)
                except sqlite3.Error:
                    logger.warning("Bot shutdown audit unavailable; startup recovery will fail unfinished work closed")
                for running in workers:
                    if running:
                        running.cancel()
                await asyncio.gather(*(running for running in workers if running), return_exceptions=True)

    application = FastAPI(title="Trading Dashboard API", lifespan=lifespan)
    application.state.database = database
    application.state.repository = repository
    application.state.paper = paper
    application.state.decisions = decisions
    application.state.interactions = interactions
    application.state.reviews = reviews
    application.state.bot = bot
    application.state.voice = voice
    application.state.live_verification = verification

    @application.get("/api/live-verification/status")
    async def live_verification_status():
        try:
            return await asyncio.to_thread(verification.status)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Verification audit database unavailable") from error

    @application.exception_handler(VoiceFailure)
    async def voice_failure_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.record)

    @application.get("/api/voice/config")
    async def voice_configuration():
        return voice.config()

    @application.post("/api/voice/sessions", status_code=201)
    async def start_read_only_voice(request: VoiceSessionRequest):
        try:
            return await voice.create(request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Voice evidence database unavailable") from error

    @application.post("/api/voice/sessions/{session_id}/stop")
    async def stop_read_only_voice(session_id: UUID):
        try:
            return await asyncio.to_thread(voice.stop, str(session_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Voice evidence database unavailable") from error

    @application.get("/api/voice/sessions/{session_id}")
    async def saved_voice_session(session_id: UUID):
        try:
            return await asyncio.to_thread(voice.get, str(session_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Voice evidence database unavailable") from error

    @application.post("/api/voice/sessions/{session_id}/question")
    async def mock_voice_question(session_id: UUID, request: VoiceQuestionRequest):
        try:
            return await asyncio.to_thread(voice.question, str(session_id), request.question)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Voice evidence database unavailable") from error

    @application.exception_handler(BotFailure)
    async def bot_failure_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.record)

    @application.post("/api/bot/start", status_code=201)
    async def start_simulated_bot(request: BotStartRequest):
        try:
            return await asyncio.to_thread(bot.start, request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Simulated bot database unavailable") from error

    @application.post("/api/bot/runs/{run_id}/stop")
    async def stop_simulated_bot(run_id: UUID):
        try:
            return await asyncio.to_thread(bot.stop, str(run_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Simulated bot database unavailable") from error

    @application.get("/api/bot/status")
    async def simulated_bot_status(account_id: Union[Literal["live"], UUID] = "live"):
        try:
            return await asyncio.to_thread(bot.status, str(account_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Simulated bot database unavailable") from error

    @application.post("/api/bot/steps/{step_id}/analyze")
    async def analyze_bot_candle(step_id: UUID, request: BotAnalyzeRequest):
        try:
            return await bot.analyze(str(step_id), request.image_data_url)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Simulated bot database unavailable") from error

    @application.post("/api/bot/steps/{step_id}/capture-failure")
    async def unavailable_bot_capture(step_id: UUID, request: BotCaptureFailureRequest):
        try:
            return await asyncio.to_thread(bot.capture_failure, str(step_id), request.reason)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Simulated bot database unavailable") from error

    @application.exception_handler(ReviewFailure)
    async def review_failure_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.record)

    @application.post("/api/reviews", status_code=201)
    async def review_saved_proposal(request: ReviewRequest):
        try:
            return await reviews.review(request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Review database unavailable") from error

    @application.get("/api/reviews/{review_id}")
    async def saved_review(review_id: UUID):
        try:
            result = await asyncio.to_thread(reviews.get_review, str(review_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Review database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="Review does not exist")
        if result["status"] == "in_progress":
            return JSONResponse(status_code=409, content=result)
        return result

    @application.get("/api/decisions/{decision_id}/review")
    async def review_for_decision(decision_id: UUID):
        try:
            result = await asyncio.to_thread(reviews.get_for_decision, str(decision_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Review database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="No completed review exists for this decision")
        if result["status"] == "in_progress":
            return JSONResponse(status_code=409, content=result)
        return result

    @application.middleware("http")
    async def bound_chart_image_request(request, call_next):
        image_request = request.url.path == "/api/vision" or (
            request.url.path.startswith("/api/bot/steps/") and request.url.path.endswith("/analyze"))
        voice_request = request.url.path.startswith("/api/voice/")
        if voice_request and request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse(status_code=403, content={"status": "origin_rejected", "explanation": "Use the workstation's same-origin voice interface"})
        if request.method == "POST" and (image_request or voice_request):
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > (131_072 if voice_request else 3 * 1024 * 1024):
                    return JSONResponse(status_code=413, content={
                        "status": "request_too_large" if voice_request else "image_too_large",
                        "explanation": "Voice request exceeds 128 KiB" if voice_request else "Chart analysis request exceeds 3 MiB",
                        "read_only": True, "execution_eligible": False,
                    })
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        if voice_request:
            response.headers["Cache-Control"] = "no-store"
        return response

    @application.exception_handler(InteractionFailure)
    async def interaction_failure_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.record)

    @application.post("/api/vision", status_code=201)
    async def analyze_chart(request: VisionRequest):
        try:
            return await interactions.analyze(request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Analysis database unavailable") from error

    @application.get("/api/vision/{analysis_id}")
    async def saved_chart_analysis(analysis_id: UUID):
        try:
            result = await asyncio.to_thread(interactions.get_vision, str(analysis_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Analysis database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="Chart analysis does not exist")
        return result

    @application.get("/api/vision/{analysis_id}/image")
    async def saved_chart_image(analysis_id: UUID):
        try:
            image = await asyncio.to_thread(interactions.image, str(analysis_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Analysis database unavailable") from error
        if image is None:
            raise HTTPException(status_code=404, detail="Chart image does not exist")
        return Response(image, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @application.post("/api/chat", status_code=201)
    async def ask_saved_context(request: ChatRequest):
        try:
            return await interactions.chat(request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Chat database unavailable") from error

    @application.get("/api/chat/{message_id}")
    async def saved_chat(message_id: UUID):
        try:
            result = await asyncio.to_thread(interactions.get_chat, str(message_id))
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Chat database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="Chat message does not exist")
        return result

    @application.exception_handler(DecisionFailure)
    async def decision_failure_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.record)

    @application.post("/api/decision-snapshots", status_code=201)
    async def create_decision_snapshot(request: SnapshotRequest):
        try:
            return await asyncio.to_thread(decisions.create_snapshot, request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Decision database unavailable") from error

    @application.get("/api/decision-snapshots/{snapshot_id}")
    async def decision_snapshot(snapshot_id: str):
        try:
            result = await asyncio.to_thread(decisions.get_snapshot, snapshot_id)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Decision database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="Snapshot does not exist")
        return result

    @application.post("/api/decisions", status_code=201)
    async def request_decision(request: DecisionRequest):
        try:
            analyst_error = None
            try:
                result = await decisions.request(request.snapshot_id)
            except DecisionFailure as error:
                if not request.review:
                    raise
                result, analyst_error = error.record, error.http_status
            if request.review:
                try:
                    result["review"] = await reviews.review(ReviewRequest(
                        decision_id=result["decision_id"], vision_id=request.vision_id))
                except ReviewFailure as error:
                    return JSONResponse(status_code=analyst_error or error.http_status,
                                        content=dict(result, review=error.record))
                if analyst_error:
                    return JSONResponse(status_code=analyst_error, content=result)
            return result
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Decision database unavailable") from error

    @application.get("/api/decisions/{decision_id}")
    async def saved_decision(decision_id: UUID):
        try:
            result = await asyncio.to_thread(decisions.get_decision, str(decision_id))
            if result is not None:
                review = await asyncio.to_thread(reviews.get_for_decision, str(decision_id))
                if review is not None and review["status"] != "in_progress":
                    result["review"] = review
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Decision database unavailable") from error
        if result is None:
            raise HTTPException(status_code=404, detail="Decision does not exist")
        return result

    @application.get("/health")
    def health():
        try:
            database.check_health()
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Database unavailable") from error
        return {"status": "ok", "database": "ok"}

    @application.get("/feed/status")
    async def feed_status():
        return application.state.feed.status()

    @application.get("/observations")
    async def observations():
        rows = await asyncio.to_thread(repository.current, "AAPL", SOURCE)
        return {"status": application.state.feed.status(),
                "observations": [row.model_dump(mode="json") for row in rows[-390:]]}

    @application.get("/history")
    async def history(symbol: Literal["AAPL"] = "AAPL",
                      timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m",
                      dataset: Literal["raw", "polling", "auto"] = "raw", as_of: Optional[datetime] = None,
                      sma_short: Optional[str] = None, sma_long: Optional[str] = None):
        try:
            periods = sma_periods(sma_short, sma_long)
            if dataset == "auto":
                if as_of is not None:
                    raise ValueError("Automatic live dataset selection does not accept an as-of clock; select raw or polling")
                result = await application.state.live_feed.snapshot(timeframe)
            else:
                result = await asyncio.to_thread(history_service.calculate, symbol=symbol, timeframe=timeframe,
                                                 dataset=dataset, as_of=as_of)
            return await asyncio.to_thread(with_sma, result, periods)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="History database unavailable") from error

    replay_service = ReplayService(RawObservationRepository(database), history_service)

    @application.get("/replay/catalog")
    async def replay_catalog():
        try:
            return await asyncio.to_thread(replay_service.catalog)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Replay database unavailable") from error

    async def calculate_replay(symbol, start, end, timeframe, cursor, high_water, advance, sma_short, sma_long):
        periods = sma_periods(sma_short, sma_long)
        result = await asyncio.to_thread(replay_service.frame, symbol=symbol, start=start, end=end,
                                         timeframe=timeframe, cursor=cursor, high_water=high_water, advance=advance)
        return await asyncio.to_thread(with_sma, result, periods)

    @application.get("/replay/frame")
    async def replay_frame(start: datetime, end: datetime, symbol: Literal["AAPL"] = "AAPL",
                           timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m",
                           cursor: int = Query(0, ge=0), high_water: Optional[int] = Query(None, ge=0),
                           advance: bool = True, sma_short: Optional[str] = None,
                           sma_long: Optional[str] = None):
        try:
            return await calculate_replay(symbol, start, end, timeframe, cursor, high_water, advance, sma_short, sma_long)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Replay database unavailable") from error

    @application.post("/paper/replay/{account_id}/frame")
    async def paper_replay_frame(account_id: UUID, start: datetime, end: datetime, symbol: Literal["AAPL"] = "AAPL",
                                 timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m",
                                 cursor: int = Query(0, ge=0), high_water: Optional[int] = Query(None, ge=0),
                                 advance: bool = False, sma_short: Optional[str] = None, sma_long: Optional[str] = None):
        try:
            result = await calculate_replay(symbol, start, end, timeframe, cursor, high_water, advance, sma_short, sma_long)
            await asyncio.to_thread(paper.apply_replay_frame, str(account_id), start=start, end=end,
                                    previous=cursor, replay=result["replay"], advance=advance)
            return dict(result, paper_account_id=str(account_id))
        except PaperConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Paper replay database unavailable") from error

    def calculate_backtest(request):
        return run_backtest(request, raw_repository.arrivals())

    @application.post("/backtest/run")
    async def backtest(request: BacktestRequest):
        try:
            return await asyncio.to_thread(calculate_backtest, request)
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Historical observation database unavailable") from error

    @application.get("/paper/accounts/{account_id}")
    async def paper_account(account_id: Union[Literal["live"], UUID]):
        try:
            return await asyncio.to_thread(paper.snapshot, str(account_id))
        except PaperAccountMissing as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Paper account database unavailable") from error

    @application.post("/paper/accounts/{account_id}/orders")
    async def paper_order(account_id: Union[Literal["live"], UUID], request: PaperOrderRequest):
        try:
            return await asyncio.to_thread(paper.submit, str(account_id), request)
        except PaperAccountMissing as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except PaperConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(status_code=503, detail="Paper account database unavailable") from error

    @application.websocket("/ws/candles")
    async def candle_socket(websocket: WebSocket, symbol: Literal["AAPL"] = "AAPL",
                            timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m",
                            sma_short: Optional[str] = None, sma_long: Optional[str] = None):
        try:
            periods = sma_periods(sma_short, sma_long)
        except ValueError as error:
            await websocket.close(code=1008, reason=str(error))
            return
        await websocket.accept()
        live = application.state.live_feed
        queue = live.subscribe()

        async def send_states():
            first = True
            while True:
                if not first:
                    try:
                        await asyncio.wait_for(queue.get(), timeout=5)
                    except asyncio.TimeoutError:
                        pass  # Recompute completion and status even without new prices.
                try:
                    message = await live.snapshot(timeframe)
                    message = await asyncio.to_thread(with_sma, message, periods)
                except (sqlite3.Error, ValueError):
                    await websocket.close(code=1011, reason="Candle calculation unavailable")
                    return
                message["type"] = "snapshot" if first else "candles"
                await websocket.send_json(message)
                first = False

        async def receive_disconnect():
            while True:
                await websocket.receive_text()

        sender, receiver = asyncio.create_task(send_states()), asyncio.create_task(receive_disconnect())
        try:
            done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
            for running in done:
                running.result()
        except (WebSocketDisconnect, OSError, asyncio.CancelledError):
            pass
        finally:
            live.clients.discard(queue)
            sender.cancel()
            receiver.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(sender, receiver, return_exceptions=True)

    @application.websocket("/ws/market")
    async def market_socket(websocket: WebSocket):
        await websocket.accept()
        feed = application.state.feed
        queue = feed.subscribe()

        async def send_updates():
            rows = await asyncio.to_thread(repository.current, "AAPL", SOURCE)
            await websocket.send_json({"type": "snapshot", "status": feed.status(),
                                       "observations": [row.model_dump(mode="json") for row in rows[-390:]]})
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=5)
                except asyncio.TimeoutError:
                    message = {"type": "status", "status": feed.status()}
                if message is None:
                    await websocket.close(code=1013, reason="Slow consumer; reconnect for snapshot")
                    return
                await websocket.send_json(message)

        async def receive_disconnect():
            while True:
                await websocket.receive_text()

        sender = asyncio.create_task(send_updates())
        receiver = asyncio.create_task(receive_disconnect())
        try:
            done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, OSError, asyncio.CancelledError):
            pass
        finally:
            feed.clients.discard(queue)
            for task in (sender, receiver):
                task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(sender, receiver, return_exceptions=True)

    return application


app = create_app()
