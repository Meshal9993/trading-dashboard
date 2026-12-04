"""Prompt 10 API checks use constructed observations and disposable accounts only."""
import asyncio
import copy
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import httpx
from fastapi.testclient import TestClient

from backend.app.db.raw_observations import RawObservationRepository
from backend.app.main import create_app
from backend.app.services.decision_provider import ProviderUnavailable


START = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
UP_CLOSES = [13, 10, 7, 13, 19]
DOWN_CLOSES = UP_CLOSES + [7, 1]
SNAPSHOTS = "/api/decision-snapshots"
DECISIONS = "/api/decisions"
REQUEST = {"symbol": "AAPL", "account_id": "live", "timeframe": "1m",
           "short_period": 2, "long_period": 3, "order_quantity": 1}
PAPER_TABLES = ("paper_accounts", "paper_orders", "paper_fills", "paper_pnl_history")
MARKET_TABLES = ("raw_observations", "observation_arrivals", "market_observations")


class FixedProvider:
    name = "test-double"
    model = "fixed-offline-v1"
    timeout_seconds = 0.05

    def __init__(self, reply=None, error=None, delay=0):
        self.reply = reply if reply is not None else {
            "action": "HOLD", "quantity": 0, "explanation": "Constructed provider reply."}
        self.error = error
        self.delay = delay
        self.calls = []

    async def decide(self, snapshot):
        self.calls.append(copy.deepcopy(snapshot))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return copy.deepcopy(self.reply)


class Session:
    def __init__(self, path, provider=None, closes=UP_CLOSES):
        self.path = path
        self.now = START + timedelta(minutes=len(closes), seconds=10)
        options = {"decision_provider": provider} if provider is not None else {}
        self.app = create_app(path, feed_enabled=False, stream_enabled=False,
                              stream_clock=lambda: self.now, **options)

    def seed(self, closes=UP_CLOSES):
        repository = RawObservationRepository(self.app.state.database)
        return [self.quote(repository, minute, price) for minute, price in enumerate(closes)]

    @staticmethod
    def quote(repository, minute, price, receipt=None, **correction):
        event = START + timedelta(minutes=minute, seconds=5)
        return repository.record(
            {"id": "AAPL", "time": int(event.timestamp() * 1000), "price": price,
             "day_volume": str(1000 + minute * 10), "exchange": "NMS"},
            receipt or START + timedelta(minutes=minute + 1), **correction)

    def tables(self, names=PAPER_TABLES):
        with self.app.state.database.connect() as connection:
            return {name: [tuple(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY rowid")]
                    for name in names}


def snapshot(client, **changes):
    response = client.post(SNAPSHOTS, json={**REQUEST, **changes})
    assert response.status_code == 201, response.text
    value = response.json()
    assert re.fullmatch(r"ds_[0-9a-f]{64}", value["snapshot_id"])
    return value


def decide(client, frozen, expected=201):
    response = client.post(DECISIONS, json={"snapshot_id": frozen["snapshot_id"]})
    assert response.status_code == expected, response.text
    value = response.json()
    assert value["decision_id"]
    assert value["read_only"] is True
    assert value["execution_eligible"] is False
    assert client.get(f"{DECISIONS}/{value['decision_id']}").json() == value
    return value


def test_default_mock_buy_is_audited_without_modifying_account_or_market_data(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        frozen = snapshot(client)
        assert frozen["candle"]["close"] == 19
        assert frozen["sma"]["short"] == 16
        assert frozen["sma"]["long"] == 13
        assert frozen["sma"]["crossover"] == "up"
        assert frozen["account"]["cash_micros"] == 1_000_000_000
        assert frozen["account"]["shares"] == 0
        assert frozen["observations"]
        assert snapshot(client)["snapshot_id"] == frozen["snapshot_id"]
        result = decide(client, frozen)
        assert result["status"] == "valid"
        assert (result["action"], result["quantity"]) == ("BUY", 1)
        assert result["provider"] == "mock"
        assert result["explanation"]
        assert result["evidence_reference"]
        assert result["snapshot_id"] == frozen["snapshot_id"]
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_injected_hold_has_separate_provider_identity_and_frozen_input(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        result = decide(client, frozen)
        assert (result["status"], result["action"], result["quantity"]) == ("valid", "HOLD", 0)
        assert (result["provider"], result["model"]) == (provider.name, provider.model)
        assert provider.calls == [frozen]


def test_sell_uses_frozen_position_and_downward_crossover(tmp_path):
    provider = FixedProvider({"action": "SELL", "quantity": 1, "explanation": "Offline sale proposal."})
    setup = Session(tmp_path / "decisions.sqlite3", provider, DOWN_CLOSES)
    with TestClient(setup.app) as client:
        setup.seed(DOWN_CLOSES)
        # Constructed account fixture, never the saved application account.
        with setup.app.state.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cash_micros=600000000, shares=4 WHERE id='live'")
        before = setup.tables()
        frozen = snapshot(client)
        assert frozen["sma"]["crossover"] == "down"
        result = decide(client, frozen)
        assert (result["status"], result["action"], result["quantity"]) == ("valid", "SELL", 1)
        assert setup.tables() == before


@pytest.mark.parametrize("reply", [
    {"action": "WAIT", "quantity": 0, "explanation": "Invalid action."},
    {"action": "buy", "quantity": 1, "explanation": "Wrong case."},
    {"action": "BUY", "quantity": True, "explanation": "Boolean quantity."},
    {"action": "BUY", "quantity": "1", "explanation": "String quantity."},
    {"action": "BUY", "quantity": 1.5, "explanation": "Fractional quantity."},
    {"action": "BUY", "quantity": 0, "explanation": "Zero purchase."},
    {"action": "BUY", "quantity": -1, "explanation": "Negative purchase."},
    {"action": "BUY", "quantity": 1_000_001, "explanation": "Excess quantity."},
    {"action": "HOLD", "quantity": 1, "explanation": "Hold cannot trade."},
    {"action": "BUY", "quantity": 1, "explanation": "   "},
    {"action": "BUY", "quantity": 1, "explanation": "Extra field.", "symbol": "MSFT"},
    {"action": "BUY", "quantity": 1},
    ["BUY", 1], "not-json", None,
])
def test_malformed_provider_outputs_are_rejected_and_audited(tmp_path, reply):
    provider = FixedProvider()
    provider.reply = reply
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        result = decide(client, snapshot(client), 422)
        assert result["status"] == "invalid_output"
        assert result["validation_errors"]
        assert setup.tables() == before


@pytest.mark.parametrize("action,quantity,changes", [
    ("BUY", 2, {}),  # Model cannot override the configured order size.
    ("BUY", 100, {"order_quantity": 100}),  # Unaffordable at frozen close.
    ("SELL", 1, {}),  # Flat account and unsupported signal.
])
def test_unsafe_well_formed_proposals_cannot_change_the_account(tmp_path, action, quantity, changes):
    provider = FixedProvider({"action": action, "quantity": quantity, "explanation": "Unsafe offline proposal."})
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        result = decide(client, snapshot(client, **changes), 422)
        assert result["status"] == "invalid_decision"
        assert result["validation_errors"]
        assert setup.tables() == before


@pytest.mark.parametrize("changes", [
    {"symbol": "MSFT"}, {"account_id": "arbitrary"}, {"timeframe": "2m"},
    {"short_period": 3, "long_period": 3}, {"short_period": True},
    {"order_quantity": 0}, {"order_quantity": True}, {"order_quantity": "1"},
    {"order_quantity": 1_000_001}, {"unknown": "field"},
])
def test_invalid_snapshot_requests_are_rejected_before_provider_call(tmp_path, changes):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        response = client.post(SNAPSHOTS, json={**REQUEST, **changes})
        assert response.status_code == 422
        assert provider.calls == []


@pytest.mark.parametrize("closes,status", [([], "missing_market_data"), ([13, 10], "incomplete_snapshot")])
def test_missing_completed_data_or_sma_warmup_has_distinct_audit_status(tmp_path, closes, status):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed(closes)
        before = setup.tables()
        response = client.post(SNAPSHOTS, json=REQUEST)
        assert response.status_code == 422, response.text
        result = response.json()
        assert result["status"] == status
        assert result["decision_id"]
        assert client.get(f"{DECISIONS}/{result['decision_id']}").json() == result
        assert provider.calls == []
        assert setup.tables() == before


def test_latest_forming_candle_does_not_enter_frozen_sma(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        setup.seed()
        Session.quote(RawObservationRepository(setup.app.state.database), 5, 999,
                      receipt=setup.now)
        frozen = snapshot(client)
        assert frozen["candle"]["timestamp"] == "2026-11-09T15:04:00Z"
        assert (frozen["sma"]["short"], frozen["sma"]["long"]) == (16, 13)


def test_expired_snapshot_is_audited_without_calling_provider(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        setup.now += timedelta(seconds=181)
        result = decide(client, frozen, 409)
        assert result["status"] == "stale_snapshot"
        assert provider.calls == []


def test_candle_aging_out_invalidates_snapshot_before_snapshot_ttl(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    setup.now = START + timedelta(minutes=5, seconds=100)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        setup.now += timedelta(seconds=81)  # Snapshot age 81s, candle age 181s.
        result = decide(client, frozen, 409)
        assert result["status"] == "stale_snapshot"
        assert provider.calls == []


def test_snapshot_that_expires_during_provider_call_is_not_validated_as_current(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)

    async def late_reply(frozen):
        setup.now += timedelta(seconds=181)
        return {"action": "HOLD", "quantity": 0, "explanation": "A delayed offline reply."}

    provider.decide = late_reply
    with TestClient(setup.app) as client:
        setup.seed()
        result = decide(client, snapshot(client), 409)
        assert result["status"] == "stale_snapshot"


def test_provider_mutation_cannot_override_frozen_account_limits(tmp_path):
    provider = FixedProvider()

    async def mutate(frozen):
        frozen["account"]["cash_micros"] = 10_000_000_000_000
        return {"action": "BUY", "quantity": 100, "explanation": "Unsafe mutated input."}

    provider.decide = mutate
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client, order_quantity=100)
        before = setup.tables()
        result = decide(client, frozen, 422)
        assert result["status"] == "invalid_decision"
        assert client.get(f"{SNAPSHOTS}/{frozen['snapshot_id']}").json() == frozen
        assert setup.tables() == before


def test_account_change_during_provider_call_requires_a_new_snapshot(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)

    async def changed_account(frozen):
        # A concurrent manual account event is modeled entirely in this test DB.
        with setup.app.state.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cash_micros=999000000 WHERE id='live'")
        return {"action": "BUY", "quantity": 1, "explanation": "Reply to the earlier account state."}

    provider.decide = changed_account
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables(PAPER_TABLES[1:])
        result = decide(client, snapshot(client), 409)
        assert result["status"] == "stale_snapshot"
        assert client.get("/paper/accounts/live").json()["cash_micros"] == 999_000_000
        assert setup.tables(PAPER_TABLES[1:]) == before


def test_stale_market_data_is_not_presented_as_an_eligible_snapshot(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        setup.now += timedelta(minutes=10)
        response = client.post(SNAPSHOTS, json=REQUEST)
        assert response.status_code == 409, response.text
        assert response.json()["status"] == "stale_snapshot"
        assert provider.calls == []


@pytest.mark.parametrize("provider,status,http_status", [
    (FixedProvider(error=ProviderUnavailable("Controlled unavailable feed.")), "provider_unavailable", 503),
    (FixedProvider(delay=0.2), "provider_timeout", 504),
    (FixedProvider(error=RuntimeError("Private provider details must not leak.")), "provider_unavailable", 503),
])
def test_provider_failures_are_audited_without_execution(tmp_path, provider, status, http_status):
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        result = decide(client, snapshot(client), http_status)
        assert result["status"] == status
        assert "Private provider details" not in str(result)
        assert setup.tables() == before


def test_revision_cannot_change_saved_snapshot_and_new_snapshot_is_distinct(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        arrivals = setup.seed()
        original = snapshot(client)
        setup.now += timedelta(seconds=1)
        Session.quote(RawObservationRepository(setup.app.state.database), 4, 1,
                      receipt=setup.now, correction_of=arrivals[-1].observation_id,
                      correction_evidence="Constructed Stage 1 revision.")
        assert client.get(f"{SNAPSHOTS}/{original['snapshot_id']}").json() == original
        revised = snapshot(client)
        assert revised["snapshot_id"] != original["snapshot_id"]
        assert revised["candle"]["close"] == 1
        assert original["candle"]["close"] == 19


def test_snapshots_and_decisions_survive_restart_and_sql_updates_are_blocked(tmp_path):
    path = tmp_path / "decisions.sqlite3"
    setup = Session(path)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        result = decide(client, frozen)
        for sql in ("UPDATE decision_snapshots SET payload_json='{}' WHERE snapshot_id=?",
                    "DELETE FROM decision_snapshots WHERE snapshot_id=?"):
            with pytest.raises(sqlite3.IntegrityError):
                with setup.app.state.database.connect() as connection:
                    connection.execute(sql, (frozen["snapshot_id"],))
    restart = Session(path)
    with TestClient(restart.app) as client:
        assert client.get(f"{SNAPSHOTS}/{frozen['snapshot_id']}").json() == frozen
        assert client.get(f"{DECISIONS}/{result['decision_id']}").json() == result
        assert client.get("/paper/accounts/live").json()["orders"] == []


def test_replay_snapshot_uses_account_cursor_and_never_later_revision(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        arrivals = setup.seed()
        boundary = arrivals[-1].arrival_sequence
        repository = RawObservationRepository(setup.app.state.database)
        Session.quote(repository, 4, 1, receipt=setup.now + timedelta(seconds=1),
                      correction_of=arrivals[-1].observation_id,
                      correction_evidence="Constructed revision after replay cutoff.")
        account_id = str(uuid4())
        with setup.app.state.database.connect() as connection:
            connection.execute(
                "INSERT INTO paper_accounts(id,replay_start,replay_end,high_water,cursor) VALUES (?,?,?,?,?)",
                (account_id, START.isoformat(), (START + timedelta(hours=1)).isoformat(), boundary + 1, boundary))
        frozen = snapshot(client, account_id=account_id)
        assert frozen["candle"]["close"] == 19
        assert frozen["arrival_sequence"] == boundary
        assert all(row["arrival_sequence"] <= boundary for row in frozen["observations"])


def test_future_source_and_receipt_observations_cannot_enter_snapshot_context(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        setup.seed()
        repository = RawObservationRepository(setup.app.state.database)
        future_source = Session.quote(repository, 8, 500, receipt=setup.now)
        future_receipt = Session.quote(repository, 2, 700,
                                       receipt=setup.now + timedelta(minutes=1))
        frozen = snapshot(client)
        ids = {row["observation_id"] for row in frozen["observations"]}
        assert future_source.observation_id not in ids
        assert future_receipt.observation_id not in ids
        assert len(frozen["observations"]) == len(UP_CLOSES)
        assert frozen["candle"]["close"] == 19
        assert (frozen["sma"]["short"], frozen["sma"]["long"]) == (16, 13)


def test_higher_timeframe_partial_coverage_is_ineligible_for_a_decision(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    setup.now = START + timedelta(minutes=10, seconds=10)
    with TestClient(setup.app) as client:
        repository = RawObservationRepository(setup.app.state.database)
        # Two completed five-minute intervals; minute 2 was never observed.
        for minute in (0, 1, 3, 4, 5, 6, 7, 8, 9):
            Session.quote(repository, minute, 100 + minute)
        before = setup.tables()
        response = client.post(SNAPSHOTS, json={**REQUEST, "timeframe": "5m",
                                               "short_period": 1, "long_period": 2})
        assert response.status_code == 422, response.text
        result = response.json()
        assert result["status"] == "incomplete_snapshot"
        assert "partially covered" in result["explanation"]
        assert client.get(f"{DECISIONS}/{result['decision_id']}").json() == result
        assert provider.calls == []
        assert setup.tables() == before


def test_missing_replay_account_is_audited_without_creating_an_account(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        response = client.post(SNAPSHOTS, json={**REQUEST, "account_id": str(uuid4())})
        assert response.status_code == 404, response.text
        result = response.json()
        assert result["status"] == "missing_account"
        assert client.get(f"{DECISIONS}/{result['decision_id']}").json() == result
        assert provider.calls == []
        assert setup.tables() == before


def test_replay_cursor_advance_during_provider_call_invalidates_snapshot(tmp_path):
    provider = FixedProvider()
    setup = Session(tmp_path / "decisions.sqlite3", provider)
    account_id = str(uuid4())

    async def advanced_replay(frozen):
        with setup.app.state.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cursor=cursor+1 WHERE id=?", (account_id,))
        return {"action": "HOLD", "quantity": 0, "explanation": "Reply after replay advanced."}

    provider.decide = advanced_replay
    with TestClient(setup.app) as client:
        arrivals = setup.seed()
        boundary = arrivals[-1].arrival_sequence
        Session.quote(RawObservationRepository(setup.app.state.database), 5, 8)
        with setup.app.state.database.connect() as connection:
            connection.execute(
                "INSERT INTO paper_accounts(id,replay_start,replay_end,high_water,cursor) VALUES (?,?,?,?,?)",
                (account_id, START.isoformat(), (START + timedelta(hours=1)).isoformat(), boundary + 1, boundary))
        frozen = snapshot(client, account_id=account_id)
        before = setup.tables(PAPER_TABLES[1:])
        result = decide(client, frozen, 409)
        assert result["status"] == "stale_snapshot"
        assert "Replay account advanced" in result["explanation"]
        assert setup.tables(PAPER_TABLES[1:]) == before


def test_configured_real_provider_is_disabled_and_makes_no_network_request(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_DECISION_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "constructed-offline-placeholder")
    requests = []

    async def forbidden_network(client, request, **kwargs):
        requests.append(request)
        raise AssertionError("Stage 1 must never send a provider request")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden_network)
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        result = decide(client, snapshot(client), 503)
        assert result["status"] == "provider_unavailable"
        assert result["provider"] == "openai"
        assert "constructed-offline-placeholder" not in str(result)
        assert requests == []
        assert setup.tables() == before


def test_unknown_snapshot_and_decision_return_clear_not_found(tmp_path):
    setup = Session(tmp_path / "decisions.sqlite3")
    with TestClient(setup.app) as client:
        assert client.get(SNAPSHOTS + "/ds_" + "0" * 64).status_code == 404
        assert client.get(DECISIONS + "/" + str(uuid4())).status_code == 404
        assert client.post(DECISIONS, json={"snapshot_id": "ds_" + "0" * 64}).status_code == 404
