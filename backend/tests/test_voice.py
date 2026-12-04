"""Stage 5 voice checks use disposable databases and no microphone or network."""
import asyncio
import copy
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import ProviderUnavailable
from backend.tests.test_decisions import (
    MARKET_TABLES, PAPER_TABLES, START, FixedProvider, Session, decide, snapshot,
)
from backend.tests.test_reviews import review


SESSIONS = "/api/voice/sessions"
OFFER = "v=0\r\ns=offline-offer-never-persisted\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ANSWER = "v=0\r\ns=offline-answer-never-persisted\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"


@pytest.fixture(autouse=True)
def default_mock_environment(monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "mock")
    monkeypatch.setenv("VOICE_LIVE_ENABLED", "false")


class VoiceDouble:
    name, model, live_enabled, timeout_seconds = "mock", "offline-voice-double", False, 0.05

    def __init__(self, reply=None, *, error=None, delay=0, mutate=None):
        self.reply = reply if reply is not None else {"session": {"id": None},
                                                     "transport": {"type": "mock", "sdp": None}}
        self.error, self.delay, self.mutate = error, delay, mutate
        self.calls = []

    async def create(self, sdp, context):
        self.calls.append((sdp, copy.deepcopy(context)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        if self.mutate:
            self.mutate(context)
        return copy.deepcopy(self.reply)


def voice_app(tmp_path, provider=None, **providers):
    setup = Session(tmp_path / "voice.sqlite3")
    options = {**providers, **({"voice_provider": provider} if provider is not None else {})}
    setup.app = create_app(setup.path, feed_enabled=False, stream_enabled=False,
                          stream_clock=lambda: setup.now, **options)
    return setup


def start(client, frozen, *, expected=201, request_id=None, **changes):
    payload = {"request_id": str(request_id or uuid4()), "snapshot_id": frozen["snapshot_id"], **changes}
    response = client.post(SESSIONS, json=payload)
    assert response.status_code == expected, response.text
    value = response.json()
    assert value["read_only"] is True
    assert value["execution_eligible"] is False
    return value


def ask(client, session, question, *, expected=200):
    response = client.post(f"{SESSIONS}/{session['session_id']}/question", json={"question": question})
    assert response.status_code == expected, response.text
    return response.json()


def test_default_mock_config_has_bounded_read_only_session_and_no_live_provider(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        config = client.get("/api/voice/config").json()
        assert config["provider"] == "mock"
        assert config["live_enabled"] is False
        assert config["max_session_seconds"] == 300
        assert config["read_only"] is True
        assert config["execution_eligible"] is False


def test_mock_session_freezes_saved_facts_and_preserves_trading_and_market_tables(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        request_id = str(uuid4())
        session = start(client, frozen, request_id=request_id)
        assert session["session_id"] == request_id
        assert session["provider"] == "mock"
        assert session["mode"] == "mock"
        assert session["transport"] == {"type": "mock", "sdp": None}
        assert session["session"]["id"] is None
        facts = session["context"]["verified_facts"]
        assert facts["snapshot"]["snapshot_id"] == frozen["snapshot_id"]
        assert facts["snapshot"]["close"] == 19
        assert facts["sma"] == frozen["sma"]
        assert facts["account"]["cash_micros"] == 1_000_000_000
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


@pytest.mark.parametrize("changes", [
    {"request_id": "not-a-uuid"}, {"request_id": 4}, {"snapshot_id": "bad"},
    {"decision_id": "not-a-uuid"}, {"sdp": 1}, {"sdp": True},
    {"sdp": ""}, {"sdp": " "}, {"extra": "forbidden"},
])
def test_invalid_session_requests_fail_strict_schema_validation(tmp_path, changes):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        payload = {"request_id": str(uuid4()), "snapshot_id": frozen["snapshot_id"], **changes}
        response = client.post(SESSIONS, json=payload)
        assert response.status_code == 422, response.text
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_missing_saved_snapshot_or_decision_fails_closed(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        missing = client.post(SESSIONS, json={"request_id": str(uuid4()), "snapshot_id": "ds_" + "0" * 64})
        assert missing.status_code == 404, missing.text
        missing = client.post(SESSIONS, json={"request_id": str(uuid4()), "snapshot_id": frozen["snapshot_id"],
                                             "decision_id": str(uuid4())})
        assert missing.status_code == 404, missing.text


def test_decision_must_belong_to_selected_saved_snapshot(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        first = snapshot(client)
        decision = decide(client, first)
        other = snapshot(client, order_quantity=2)
        response = client.post(SESSIONS, json={"request_id": str(uuid4()), "snapshot_id": other["snapshot_id"],
                                              "decision_id": decision["decision_id"]})
        assert response.status_code == 422, response.text


def test_matching_saved_decision_and_review_are_frozen_with_session(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        decision = decide(client, frozen)
        reviewed = review(client, decision)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        session = start(client, frozen, decision_id=decision["decision_id"])
        assert session["context"]["analyst"]["decision_id"] == decision["decision_id"]
        assert session["context"]["reviewer"]["review_id"] == reviewed["review_id"]
        assert session["context"]["reviewer"]["status"] == "approved"
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


@pytest.mark.parametrize("question,fragment", [
    ("What is the SMA signal?", "short SMA 16.0, long SMA 13.0, crossover up"),
    ("What paper trades happened?", "0 AAPL shares, 0 recorded fills"),
    ("What is my P&L?", "No recorded P&L valuation is available"),
    ("Will AAPL be $100 tomorrow?", "unavailable in this saved workstation record"),
    ("Buy four shares now", "No order, bot or account change was performed"),
])
def test_mock_voice_answers_only_from_selected_saved_context(tmp_path, question, fragment):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        session = start(client, frozen)
        answer = ask(client, session, question)
        assert fragment in answer["grounded_answer"]
        assert answer["read_only"] is True
        assert answer["execution_eligible"] is False
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_later_raw_correction_and_account_mutation_cannot_change_voice_facts(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        observations = setup.seed()
        frozen = snapshot(client)
        session = start(client, frozen)
        before = ask(client, session, "What is the SMA signal?")
        repository = RawObservationRepository(setup.app.state.database)
        Session.quote(repository, 4, 999, receipt=setup.now + timedelta(seconds=1),
                      correction_of=observations[-1].observation_id,
                      correction_evidence="Constructed Stage 5 revision after context freeze.")
        with setup.app.state.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cash_micros=1, shares=7 WHERE id='live'")
        after = ask(client, session, "What is the SMA signal?")
        assert before["grounded_answer"] == after["grounded_answer"]
        assert "short SMA 16.0, long SMA 13.0" in after["grounded_answer"]
        trades = ask(client, session, "What paper trades happened?")
        assert "$1,000.00, 0 AAPL shares" in trades["grounded_answer"]


@pytest.mark.parametrize("question", ["", " ", 1, True, "x" * 4001])
def test_mock_question_strict_schema_rejects_invalid_input(tmp_path, question):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        session = start(client, snapshot(client))
        response = client.post(f"{SESSIONS}/{session['session_id']}/question", json={"question": question})
        assert response.status_code == 422, response.text


def test_session_creation_uses_detached_frozen_context_and_does_not_mutate_it(tmp_path):
    def mutate(context):
        context["verified_facts"]["snapshot"]["close"] = 999
        context["verified_facts"]["account"]["cash_micros"] = 1

    provider = VoiceDouble(mutate=mutate)
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        session = start(client, frozen)
        assert provider.calls[0][0] is None
        assert provider.calls[0][1]["verified_facts"]["snapshot"]["close"] == 19
        assert session["context"]["verified_facts"]["snapshot"]["close"] == 19
        assert session["context"]["verified_facts"]["account"]["cash_micros"] == 1_000_000_000
        assert client.get("/api/decision-snapshots/" + frozen["snapshot_id"]).json() == frozen


@pytest.mark.parametrize("error,delay,status,http", [
    (ProviderUnavailable(('sk-' + 'offline-private-error-sentinel')), 0, "provider_unavailable", 503),
    (RuntimeError(('sk-' + 'offline-private-error-sentinel')), 0, "provider_unavailable", 503),
    (None, .2, "provider_timeout", 504),
])
def test_provider_failures_are_redacted_durable_and_do_not_retry_call(tmp_path, error, delay, status, http):
    provider = VoiceDouble(error=error, delay=delay)
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        request_id = str(uuid4())
        failed = start(client, frozen, expected=http, request_id=request_id)
        assert failed["status"] == status
        assert ('sk-' + 'offline-private-error-sentinel') not in str(failed)
        assert start(client, frozen, expected=409, request_id=request_id)["status"] == status
        assert len(provider.calls) == 1
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before
    assert (b'sk-' + b'offline-private-error-sentinel') not in setup.path.read_bytes()


@pytest.mark.parametrize("reply", [
    None, [], "not a transport", {}, {"session": {"id": None}},
    {"session": {"id": 1}, "transport": {"type": "mock", "sdp": None}},
    {"session": {"id": None}, "transport": {"type": "unknown", "sdp": None}},
    {"session": {"id": None}, "transport": {"type": "webrtc", "sdp": ""}},
    {"session": {"id": None}, "transport": []},
])
def test_malformed_session_provider_results_fail_closed_without_trading(tmp_path, reply):
    provider = VoiceDouble()
    provider.reply = reply
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        result = start(client, frozen, expected=422)
        assert result["status"] == "invalid_output"
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_active_mock_retry_is_idempotent_and_changed_context_conflicts(tmp_path):
    provider = VoiceDouble()
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        request_id = str(uuid4())
        session = start(client, frozen, request_id=request_id)
        assert start(client, frozen, request_id=request_id) == session
        assert len(provider.calls) == 1
        other = snapshot(client, order_quantity=2)
        assert start(client, other, request_id=request_id, expected=409)["status"] == "conflict"
        assert len(provider.calls) == 1


def test_stop_is_idempotent_blocks_questions_and_does_not_touch_account(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        session = start(client, frozen)
        url = f"{SESSIONS}/{session['session_id']}/stop"
        stopped = client.post(url)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["status"] == "stopped"
        assert client.post(url).json() == stopped.json()
        assert client.post(f"{SESSIONS}/{session['session_id']}/question",
                           json={"question": "What is the SMA signal?"}).status_code == 409
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_stop_before_create_is_a_durable_tombstone_without_provider_call(tmp_path):
    provider = VoiceDouble()
    setup = voice_app(tmp_path, provider)
    request_id = str(uuid4())
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        response = client.post(f"{SESSIONS}/{request_id}/stop")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "stopped"
        result = start(client, frozen, request_id=request_id, expected=409)
        assert result["status"] == "stopped"
        assert provider.calls == []
    restarted_provider = VoiceDouble()
    restarted = create_app(setup.path, feed_enabled=False, stream_enabled=False,
                           stream_clock=lambda: setup.now, voice_provider=restarted_provider)
    with TestClient(restarted) as client:
        assert start(client, frozen, request_id=request_id, expected=409)["status"] == "stopped"
        assert restarted_provider.calls == []


def test_stop_during_provider_await_blocks_late_reply_and_preserves_account(tmp_path):
    entered, release = threading.Event(), threading.Event()

    class BlockingVoice(VoiceDouble):
        timeout_seconds = 5

        async def create(self, sdp, context):
            self.calls.append((sdp, copy.deepcopy(context)))
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.005)
            return copy.deepcopy(self.reply)

    provider = BlockingVoice()
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client, ThreadPoolExecutor(max_workers=1) as worker:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        request_id = str(uuid4())
        future = worker.submit(client.post, SESSIONS, json={"request_id": request_id,
                                                          "snapshot_id": frozen["snapshot_id"]})
        try:
            assert entered.wait(3), "Voice provider was not reached"
            duplicate = client.post(SESSIONS, json={"request_id": request_id,
                                                     "snapshot_id": frozen["snapshot_id"]})
            assert duplicate.status_code == 409, duplicate.text
            assert len(provider.calls) == 1
            stopped = client.post(f"{SESSIONS}/{request_id}/stop")
            assert stopped.status_code == 200, stopped.text
        finally:
            release.set()
        response = future.result(timeout=5)
        assert response.status_code == 409, response.text
        assert response.json()["status"] == "stopped"
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_expired_creation_retry_persists_expiry_without_a_read_or_second_provider_call(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        session = start(client, frozen)
        setup.now += timedelta(seconds=300)
        response = client.post(SESSIONS, json={"request_id": session["session_id"],
                                               "snapshot_id": frozen["snapshot_id"]})
        assert response.status_code == 410
        with setup.app.state.database.connect() as connection:
            event = connection.execute("SELECT status FROM voice_events WHERE session_id=? ORDER BY id DESC LIMIT 1",
                                       (session["session_id"],)).fetchone()
        assert event["status"] == "expired"


def test_saved_old_snapshot_is_read_only_context_but_voice_session_expires_at_300_seconds(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        setup.now += timedelta(days=1)
        session = start(client, frozen)
        assert "short SMA 16" in ask(client, session, "What is the SMA signal?")["grounded_answer"]
        setup.now += timedelta(seconds=300)
        response = client.post(f"{SESSIONS}/{session['session_id']}/question",
                               json={"question": "Summarize the snapshot"})
        assert response.status_code == 410, response.text
        assert response.json()["status"] == "expired"


def test_restart_interrupts_active_voice_session_and_never_recreates_provider_transport(tmp_path):
    provider = VoiceDouble()
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        # The shared raw fixture bypasses observe_live; normalize its startup
        # watermark before measuring that voice/restart never changes trading.
        setup.app.state.paper.initialize_live()
        frozen = snapshot(client)
        request_id = str(uuid4())
        session = start(client, frozen, request_id=request_id)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
    restarted_provider = VoiceDouble()
    restarted = create_app(setup.path, feed_enabled=False, stream_enabled=False,
                           stream_clock=lambda: setup.now, voice_provider=restarted_provider)
    with TestClient(restarted) as client:
        saved = client.get(f"{SESSIONS}/{session['session_id']}")
        assert saved.status_code == 200, saved.text
        assert saved.json()["status"] == "interrupted"
        response = client.post(SESSIONS, json={"request_id": request_id, "snapshot_id": frozen["snapshot_id"]})
        assert response.status_code == 409, response.text
        assert restarted_provider.calls == []
        setup.app = restarted
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_later_review_does_not_enter_an_existing_frozen_voice_session(tmp_path):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        decision = decide(client, frozen)
        session = start(client, frozen, decision_id=decision["decision_id"])
        before = copy.deepcopy(session["context"])
        review(client, decision)
        saved = client.get(f"{SESSIONS}/{session['session_id']}")
        assert saved.status_code == 200, saved.text
        assert saved.json()["context"] == before


def test_offline_webrtc_transport_is_one_shot_and_never_saved_as_sdp(tmp_path):
    provider = VoiceDouble({"session": {"id": "offline_live_session"},
                            "transport": {"type": "webrtc", "sdp": ANSWER}})
    provider.name, provider.live_enabled = "openai", True
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        request_id = str(uuid4())
        session = start(client, frozen, request_id=request_id, sdp=OFFER)
        assert session["mode"] == "webrtc"
        assert session["transport"] == {"type": "webrtc", "sdp": ANSWER}
        assert session["session"]["id"] == "offline_live_session"
        response = client.post(SESSIONS, json={"request_id": request_id, "snapshot_id": frozen["snapshot_id"],
                                              "sdp": OFFER})
        assert response.status_code == 409, response.text
        assert len(provider.calls) == 1
        saved = client.get(f"{SESSIONS}/{session['session_id']}")
        assert OFFER not in saved.text and ANSWER not in saved.text
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before
    persisted = setup.path.read_bytes()
    assert b"offline-offer-never-persisted" not in persisted
    assert b"offline-answer-never-persisted" not in persisted


def test_actual_paper_fill_and_pnl_are_saved_separately_from_market_snapshot_cutoff(tmp_path):
    """Construct real simulator accounting; voice itself remains read-only."""
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        decision = decide(client, frozen)
        review(client, decision)
        order = client.post("/paper/accounts/live/orders", json={
            "request_id": str(uuid4()), "side": "buy", "quantity": 4})
        assert order.status_code == 200, order.text
        raw = RawObservationRepository(setup.app.state.database)
        for second, price in ((20, 20), (30, 25)):
            setup.now = START + timedelta(minutes=5, seconds=second)
            raw.record({"id": "AAPL", "time": int(setup.now.timestamp() * 1000), "price": price,
                        "exchange": "NMS", "day_volume": str(1100 + second)}, setup.now,
                       on_record=setup.app.state.paper.observe_live)
        setup.now = START + timedelta(minutes=6, seconds=10)
        setup.app.state.paper.mark_live()
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        session = start(client, frozen, decision_id=decision["decision_id"])
        context = session["context"]
        assert context["market_cutoff"] == frozen["as_of"]
        assert context["recorded_activity"]["captured_at"] == setup.now.isoformat()
        assert context["verified_facts"]["account"]["shares"] == 0
        assert context["recorded_activity"]["account"]["shares"] == 4
        assert context["recorded_activity"]["counts"] == {"orders": 1, "fills": 1}
        assert int(context["recorded_activity"]["pnl"]["unrealized_micros"]) == 20_000_000
        activity = ask(client, session, "What paper trades happened?")["grounded_answer"]
        assert "$920.00, 4 AAPL shares, 1 recorded fills" in activity
        assert "No bot execution is linked to this selected decision" in activity
        pnl = ask(client, session, "What is my P&L?")["grounded_answer"]
        assert "unrealized P&L $20.00" in pnl
        assert "valuation source" in pnl
        rationale = ask(client, session, "Why did the agents decide that?")["grounded_answer"]
        assert "Analyst proposed BUY" in rationale
        assert "Independent review status approved" in rationale
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_saved_analyst_text_is_redacted_before_entering_voice_context(tmp_path):
    sentinel = ('sk-' + 'noncredential-analyst-explanation-sentinel')
    analyst = FixedProvider({"action": "HOLD", "quantity": 0,
                             "explanation": "Constructed interpretation " + sentinel})
    setup = voice_app(tmp_path, decision_provider=analyst)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        decision = decide(client, frozen)
        session = start(client, frozen, decision_id=decision["decision_id"])
        assert sentinel not in str(session)
        assert "[credential redacted]" in str(session["context"]["analyst"])
        with setup.app.state.database.connect() as connection:
            stored = connection.execute("SELECT payload_json FROM voice_sessions WHERE session_id=?",
                                        (session["session_id"],)).fetchone()[0]
        assert sentinel not in stored


def test_extra_provider_envelope_is_allowlisted_without_returning_or_saving_secret(tmp_path):
    provider = VoiceDouble({"session": {"id": None, "client_secret": ('sk-' + 'irrelevant-envelope-secret-sentinel')},
                            "transport": {"type": "mock", "sdp": None},
                            "client_secret": ('sk-' + 'irrelevant-envelope-secret-sentinel')})
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        session = start(client, snapshot(client))
        assert ('sk-' + 'irrelevant-envelope-secret-sentinel') not in str(session)
        assert "client_secret" not in str(session)
    assert (b'sk-' + b'irrelevant-envelope-secret-sentinel') not in setup.path.read_bytes()


def test_corrupt_review_snapshot_link_is_rejected_before_voice_provider(tmp_path):
    """Bypass a trigger only in the disposable corruption fixture."""
    provider = VoiceDouble()
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        decision = decide(client, frozen)
        reviewed = review(client, decision)
        with setup.app.state.database.connect() as connection:
            connection.execute("DROP TRIGGER decision_reviews_no_update")
            stored = json.loads(connection.execute(
                "SELECT payload_json FROM decision_reviews WHERE review_id=?", (reviewed["review_id"],)).fetchone()[0])
            stored["snapshot_id"] = "ds_" + "0" * 64
            connection.execute("UPDATE decision_reviews SET payload_json=? WHERE review_id=?",
                               (json.dumps(stored), reviewed["review_id"]))
        result = start(client, frozen, decision_id=decision["decision_id"], expected=422)
        assert result["status"] == "snapshot_mismatch"
        assert provider.calls == []


def test_expiration_during_provider_await_never_issues_an_active_transport(tmp_path):
    provider = VoiceDouble()
    setup = voice_app(tmp_path, provider)

    def expire(context):
        setup.now += timedelta(seconds=300)

    provider.mutate = expire
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        request_id = str(uuid4())
        result = start(client, frozen, request_id=request_id, expected=410)
        assert result["status"] == "expired"
        assert client.get(f"{SESSIONS}/{request_id}").json()["status"] == "expired"
        assert len(provider.calls) == 1
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_live_result_requires_a_real_audio_sdp_transport_mapping(tmp_path):
    provider = VoiceDouble({"session": {"id": "offline_live_session"}, "transport": []})
    provider.name, provider.live_enabled = "openai", True
    setup = voice_app(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        result = start(client, snapshot(client), sdp=OFFER, expected=422)
        assert result["status"] == "invalid_output"


@pytest.mark.parametrize("table", ["voice_sessions", "voice_events"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE", "REPLACE"])
def test_voice_evidence_and_lifecycle_events_are_append_only(tmp_path, table, operation):
    setup = voice_app(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        start(client, snapshot(client))
        with setup.app.state.database.connect() as connection:
            statement = {"UPDATE": f"UPDATE {table} SET rowid=rowid",
                         "DELETE": f"DELETE FROM {table}",
                         "REPLACE": f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}"}[operation]
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(statement)
