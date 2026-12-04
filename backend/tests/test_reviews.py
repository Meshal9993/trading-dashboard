"""Independent Stage 3 review with offline proposals and disposable accounts."""
import asyncio
import copy
import hashlib
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.db.decisions import canonical_json
from backend.app.schemas.review import ReviewRequest
from backend.app.services.decision_provider import ProviderUnavailable
from backend.tests.test_ai_interactions import png
from backend.tests.test_decisions import (
    DOWN_CLOSES, MARKET_TABLES, PAPER_TABLES, FixedProvider, Session, decide, snapshot,
)


class ReviewerDouble:
    name, model, timeout_seconds = "test-reviewer", "independent-fixed-v1", 0.05

    def __init__(self, verdict="APPROVE", reason="supported", change=None, error=None, delay=0):
        self.verdict, self.reason, self.change, self.error, self.delay = verdict, reason, change, error, delay
        self.calls = []

    async def review(self, context):
        self.calls.append(copy.deepcopy(context))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        reply = {"verdict": self.verdict, "reason_code": self.reason,
                 "explanation": "Constructed independent reviewer reply.",
                 "snapshot_id": context["snapshot"]["snapshot_id"],
                 "decision_id": context["analyst"]["decision_id"],
                 "action": context["analyst"]["action"], "quantity": context["analyst"]["quantity"]}
        return self.change(reply, context) if self.change else reply


def session(tmp_path, reviewer=None, analyst=None, closes=None):
    setup = Session(tmp_path / "review.sqlite3", closes=closes or [13, 10, 7, 13, 19])
    setup.app = create_app(setup.path, feed_enabled=False, stream_enabled=False, stream_clock=lambda: setup.now,
                          reviewer_provider=reviewer, decision_provider=analyst)
    return setup


def review(client, decision, *, vision_id=None, expected=201):
    response = client.post("/api/reviews", json={"decision_id": decision["decision_id"],
                                               **({"vision_id": vision_id} if vision_id else {})})
    assert response.status_code == expected, response.text
    record = response.json()
    assert record["read_only"] is True and record["execution_eligible"] is False
    assert client.get("/api/reviews/" + record["review_id"]).json() == record
    assert client.get("/api/decisions/" + decision["decision_id"] + "/review").json() == record
    return record


def test_approval_has_independent_roles_and_immutable_context_without_any_trade(tmp_path):
    provider = ReviewerDouble()
    setup = session(tmp_path, provider)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        analyst = decide(client, frozen)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        result = review(client, analyst)
        assert result["status"] == result["final_status"] == "approved"
        assert result["python_validation"]["valid"] is True
        assert result["analyst"] == {key: value for key, value in analyst.items()
                                      if key not in ("read_only", "execution_eligible")}
        assert result["reviewer"]["provider"] == "test-reviewer"
        assert result["reviewer"]["response"]["verdict"] == "APPROVE"
        assert provider.calls[0]["snapshot"] == frozen
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_reviewer_veto_is_persisted_despite_valid_python_proposal(tmp_path):
    setup = session(tmp_path, ReviewerDouble("REJECT", "insufficient_evidence"))
    with TestClient(setup.app) as client:
        setup.seed()
        result = review(client, decide(client, snapshot(client)))
        assert result["final_status"] == "rejected"
        assert result["python_validation"]["valid"] is True
        assert "Independent reviewer veto" in result["rejection_reasons"][0]


def test_unaffordable_buy_is_rejected_even_when_both_model_roles_agree(tmp_path):
    analyst = FixedProvider({"action": "BUY", "quantity": 100, "explanation": "Unsafe constructed analyst proposal."})
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer, analyst)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client, order_quantity=100)
        proposal = decide(client, frozen, 422)
        before = setup.tables()
        result = review(client, proposal)
        assert len(reviewer.calls) == 1
        assert result["reviewer"]["response"]["verdict"] == "APPROVE"
        assert result["final_status"] == "rejected"
        assert any("Insufficient simulated cash" in error for error in result["python_validation"]["errors"])
        assert setup.tables() == before


@pytest.mark.parametrize("action,quantity", [("SELL", 1), ("BUY", 2)])
def test_unsupported_direction_position_or_quantity_cannot_be_approved(tmp_path, action, quantity):
    setup = session(tmp_path, ReviewerDouble(), FixedProvider({
        "action": action, "quantity": quantity, "explanation": "Constructed unsupported proposal."}))
    with TestClient(setup.app) as client:
        setup.seed()
        result = review(client, decide(client, snapshot(client), 422))
        assert result["final_status"] == "rejected"
        assert result["python_validation"]["errors"]


@pytest.mark.parametrize("action,closes,shares", [("HOLD", [13, 10, 7, 13, 19], 0), ("SELL", DOWN_CLOSES, 4)])
def test_mock_reviewer_supports_hold_and_an_existing_position_sale(tmp_path, action, closes, shares):
    setup = session(tmp_path, analyst=FixedProvider({
        "action": action, "quantity": 0 if action == "HOLD" else 1, "explanation": "Constructed supported action."}), closes=closes)
    with TestClient(setup.app) as client:
        setup.seed(closes)
        if shares:
            with setup.app.state.database.connect() as connection:
                connection.execute("UPDATE paper_accounts SET cash_micros=600000000,shares=? WHERE id='live'", (shares,))
        before = setup.tables()
        result = review(client, decide(client, snapshot(client)))
        assert result["final_status"] == "approved"
        assert result["reviewer"]["provider"] == "mock-reviewer"
        assert setup.tables() == before


@pytest.mark.parametrize("change", [
    lambda reply, context: {**reply, "verdict": "APPROVE", "reason_code": "insufficient_cash"},
    lambda reply, context: {**reply, "verdict": "REJECT", "reason_code": "supported"},
    lambda reply, context: {**reply, "quantity": True},
    lambda reply, context: {**reply, "action": "BUY", "quantity": 2},
    lambda reply, context: {**reply, "decision_id": str(uuid4())},
    lambda reply, context: {**reply, "snapshot_id": "ds_" + "0" * 64},
    lambda reply, context: {**reply, "explanation": " "},
    lambda reply, context: {**reply, "extra": "forbidden"},
    lambda reply, context: ["APPROVE"],
])
def test_malformed_or_contradictory_review_is_rejected_and_saved(tmp_path, change):
    setup = session(tmp_path, ReviewerDouble(change=change))
    with TestClient(setup.app) as client:
        setup.seed()
        before = setup.tables()
        result = review(client, decide(client, snapshot(client)), expected=422)
        assert result["status"] == "invalid_output" and result["final_status"] == "rejected"
        assert setup.tables() == before


@pytest.mark.parametrize("error,delay,status,http", [
    (ProviderUnavailable("Private key-like provider detail"), 0, "provider_unavailable", 503),
    (RuntimeError("Private key-like provider detail"), 0, "provider_unavailable", 503),
    (None, .2, "provider_timeout", 504),
])
def test_provider_failures_and_retries_are_saved_without_repeating_the_call(tmp_path, error, delay, status, http):
    reviewer = ReviewerDouble(error=error, delay=delay)
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        analyst = decide(client, snapshot(client))
        result = review(client, analyst, expected=http)
        assert result["status"] == status
        assert "Private key-like" not in str(result)
        assert review(client, analyst, expected=http) == result
        assert len(reviewer.calls) == 1


def test_completed_review_retry_and_restart_return_the_same_audit_record(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        analyst = decide(client, snapshot(client))
        result = review(client, analyst)
        setup.now += timedelta(seconds=181)
        assert review(client, analyst) == result  # Historical recorded result, not a fresh authorization.
        assert len(reviewer.calls) == 1
    restart_provider = ReviewerDouble()
    restart = create_app(setup.path, feed_enabled=False, stream_enabled=False,
                         stream_clock=lambda: setup.now, reviewer_provider=restart_provider)
    with TestClient(restart) as client:
        assert review(client, analyst) == result
        assert restart_provider.calls == []
        with restart.state.database.connect() as connection:
            assert connection.execute("SELECT count(*) FROM decision_reviews").fetchone()[0] == 1


def test_stale_context_and_account_changes_cannot_pass_an_approving_reviewer(tmp_path):
    setup = session(tmp_path, ReviewerDouble())
    with TestClient(setup.app) as client:
        setup.seed()
        analyst = decide(client, snapshot(client))
        setup.now += timedelta(seconds=181)
        result = review(client, analyst)
        assert result["reviewer"]["response"]["verdict"] == "APPROVE"
        assert result["final_status"] == "rejected"
        assert any("expired" in error for error in result["python_validation"]["errors"])


def test_account_or_clock_changes_during_call_are_rechecked_after_approval(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)

    def expire(reply, context):
        setup.now += timedelta(seconds=181)
        with setup.app.state.database.connect() as connection:
            connection.execute("UPDATE paper_accounts SET cash_micros=1 WHERE id='live'")
        return reply

    reviewer.change = expire
    with TestClient(setup.app) as client:
        setup.seed()
        result = review(client, decide(client, snapshot(client)))
        assert result["final_status"] == "rejected"
        assert result["reviewer"]["response"]["verdict"] == "APPROVE"
        assert any("expired" in error for error in result["python_validation"]["errors"])


def test_reviewer_mutation_cannot_change_frozen_context_or_python_validation(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)

    def mutate(reply, context):
        context["snapshot"]["account"]["cash_micros"] = 999999999999
        context["snapshot"]["sma"]["crossover"] = "down"
        return reply

    reviewer.change = mutate
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        result = review(client, decide(client, frozen))
        assert result["final_status"] == "approved"
        assert client.get("/api/decision-snapshots/" + frozen["snapshot_id"]).json() == frozen


def test_visual_review_receives_same_png_and_named_answers_and_conflicting_retries_fail(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        analyst = decide(client, frozen)
        data = png(frozen)
        image = client.post("/api/vision", json={"snapshot_id": frozen["snapshot_id"], "image_data_url": data}).json()
        result = review(client, analyst, vision_id=image["analysis_id"])
        assert result["final_status"] == "approved"
        assert reviewer.calls[0]["evidence"]["image_data_url"] == data
        assert reviewer.calls[0]["evidence"]["vision"]["answers"] == image["answers"]
        assert review(client, analyst, vision_id=image["analysis_id"]) == result
        mismatch = client.post("/api/reviews", json={"decision_id": analyst["decision_id"]})
        assert mismatch.status_code == 409 and mismatch.json()["status"] == "conflict"
        assert len(reviewer.calls) == 1


def test_missing_or_different_snapshot_evidence_fails_before_reviewer_call(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        first = snapshot(client)
        proposal = decide(client, first)
        missing = review(client, proposal, vision_id=str(uuid4()))
        assert missing["final_status"] == "rejected" and reviewer.calls == []
        setup.now += timedelta(seconds=1)
        second = snapshot(client)
        image = client.post("/api/vision", json={"snapshot_id": second["snapshot_id"], "image_data_url": png(second)}).json()
        result = review(client, decide(client, first), vision_id=image["analysis_id"])
        assert result["final_status"] == "rejected" and reviewer.calls == []


def test_concurrent_duplicate_review_does_not_start_a_second_provider_call(tmp_path):
    entered, release = threading.Event(), threading.Event()
    reviewer = ReviewerDouble()
    reviewer.timeout_seconds = 5
    original = reviewer.review

    async def blocking(context):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(.01)
        return await original(context)

    reviewer.review = blocking
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        analyst = decide(client, snapshot(client))
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(client.post, "/api/reviews", json={"decision_id": analyst["decision_id"]})
            try:
                assert entered.wait(2)
                duplicate = client.post("/api/reviews", json={"decision_id": analyst["decision_id"]})
                assert duplicate.status_code == 409 and duplicate.json()["status"] == "in_progress"
                pending_id = duplicate.json()["review_id"]
                assert client.get("/api/reviews/" + pending_id).status_code == 409
                assert client.get("/api/decisions/" + analyst["decision_id"] + "/review").status_code == 409
                assert "review" not in client.get("/api/decisions/" + analyst["decision_id"]).json()
            finally:
                release.set()
            assert pending.result(timeout=3).json()["final_status"] == "approved"
        assert len(reviewer.calls) == 1


def test_restart_recovers_incomplete_claim_without_recalling_provider_and_late_finish_cannot_override(tmp_path):
    setup = session(tmp_path, ReviewerDouble())
    with TestClient(setup.app) as client:
        setup.seed()
        analyst = decide(client, snapshot(client))
        service = setup.app.state.reviews
        saved = service.repository.claim(service._base(service.decisions.repository.get_decision(analyst["decision_id"]), None))[1]
    reviewer = ReviewerDouble()
    restart = create_app(setup.path, feed_enabled=False, stream_enabled=False,
                         stream_clock=lambda: setup.now, reviewer_provider=reviewer)
    with TestClient(restart) as client:
        result = review(client, analyst, expected=409)
        assert result["status"] == "interrupted" and reviewer.calls == []
        saved.update(completed_at=setup.now.isoformat(), status="approved", final_status="approved")
        assert service.repository.finish(saved) == result


@pytest.mark.parametrize("table", ["decision_review_claims", "decision_reviews"])
@pytest.mark.parametrize("operation", ["UPDATE {table} SET created_at=created_at", "DELETE FROM {table}", "INSERT OR REPLACE INTO {table} SELECT * FROM {table}"])
def test_review_audit_sql_guards_prevent_changes(tmp_path, table, operation):
    setup = session(tmp_path)
    with TestClient(setup.app) as client:
        setup.seed()
        review(client, decide(client, snapshot(client)))
        if table == "decision_reviews":
            operation = operation.replace("created_at", "completed_at")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            with setup.app.state.database.connect() as connection:
                connection.execute("PRAGMA recursive_triggers=OFF")
                connection.execute(operation.format(table=table))


def test_missing_ids_and_invalid_request_fields_do_not_create_fake_analysts(tmp_path):
    setup = session(tmp_path)
    with TestClient(setup.app) as client:
        assert client.post("/api/reviews", json={"decision_id": str(uuid4())}).status_code == 404
        assert client.post("/api/reviews", json={"decision_id": "not-a-uuid"}).status_code == 422
        assert client.post("/api/reviews", json={"decision_id": str(uuid4()), "execute": True}).status_code == 422
        assert client.get("/api/reviews/" + str(uuid4())).status_code == 404


def test_existing_decision_endpoint_can_orchestrate_both_roles_without_execution(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        response = client.post("/api/decisions", json={"snapshot_id": frozen["snapshot_id"], "review": True})
        assert response.status_code == 201, response.text
        value = response.json()
        assert value["review"]["status"] == "approved"
        assert value["review"]["decision_id"] == value["decision_id"]
        assert len(reviewer.calls) == 1
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


@pytest.mark.parametrize("corrupt", [
    lambda frozen: frozen.update(symbol="MSFT"),
    lambda frozen: frozen.update(timeframe="2m"),
    lambda frozen: frozen["sma"].update(short="16"),
    lambda frozen: frozen["account"].update(cash_micros="1000"),
    lambda frozen: frozen["metadata"][-1].update(is_complete=False),
    lambda frozen: frozen.update(observations=[]),
    lambda frozen: frozen["observations"][-1].update(arrival_sequence=99999999),
    lambda frozen: frozen.update(expires_at="2027-01-01T00:00:00+00:00"),
])
def test_even_hold_cannot_bypass_malformed_or_unsupported_frozen_evidence(tmp_path, corrupt):
    """Directly construct corrupt audit input only in a disposable database."""
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = copy.deepcopy(snapshot(client))
        corrupt(frozen)
        payload = {key: value for key, value in frozen.items() if key != "snapshot_id"}
        frozen["snapshot_id"] = "ds_" + hashlib.sha256(canonical_json(payload).encode()).hexdigest()
        with setup.app.state.database.connect() as connection:
            connection.execute(
                "INSERT INTO decision_snapshots(snapshot_id,created_at,symbol,account_id,payload_json) VALUES (?,?,'AAPL','live',?)",
                (frozen["snapshot_id"], frozen["created_at"], canonical_json(frozen)))
        analyst = setup.app.state.decisions.repository.insert_decision({
            "decision_id": str(uuid4()), "snapshot_id": frozen["snapshot_id"], "created_at": setup.now.isoformat(),
            "provider": "constructed-offline", "model": "fixture", "status": "valid", "action": "HOLD", "quantity": 0,
            "explanation": "Constructed corrupt-evidence fixture", "provider_explanation": "Hold fixture",
            "evidence_reference": "/api/decision-snapshots/" + frozen["snapshot_id"], "validation_errors": [],
            "provider_output": {"action": "HOLD", "quantity": 0, "explanation": "Hold fixture"}})
        result = review(client, analyst)
        assert result["final_status"] == "rejected"
        assert result["python_validation"]["valid"] is False
        assert reviewer.calls == []


def test_malformed_snapshot_with_requested_vision_is_rejected_before_indexing_optional_evidence(tmp_path):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        raw_analyst = setup.app.state.decisions.repository.get_decision(decide(client, frozen)["decision_id"])
        malformed = copy.deepcopy(frozen)
        malformed.pop("sma")
        payload = {key: value for key, value in malformed.items() if key != "snapshot_id"}
        malformed["snapshot_id"] = "ds_" + hashlib.sha256(canonical_json(payload).encode()).hexdigest()
        with setup.app.state.database.connect() as connection:
            setup.app.state.decisions.repository.insert_snapshot(connection, malformed)
        raw_analyst.update(decision_id=str(uuid4()), snapshot_id=malformed["snapshot_id"])
        raw_analyst = setup.app.state.decisions.repository.insert_decision(raw_analyst)
        result = review(client, raw_analyst, vision_id=str(uuid4()))
        assert result["final_status"] == "rejected" and reviewer.calls == []


@pytest.mark.parametrize("change", [
    {"evidence_reference": "/api/decision-snapshots/ds_" + "0" * 64},
    {"provider_output": {"action": "SELL", "quantity": 1, "explanation": "Different proposal"}},
    {"provider_output": {"action": "BUY", "quantity": True, "explanation": "Unsafe original quantity"}},
])
def test_approving_reviewer_cannot_override_contradictory_analyst_audit_evidence(tmp_path, change):
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        setup.seed()
        original = decide(client, snapshot(client))
        corrupted = setup.app.state.decisions.repository.get_decision(original["decision_id"])
        corrupted.update(decision_id=str(uuid4()), **change)
        corrupted = setup.app.state.decisions.repository.insert_decision(corrupted)
        result = review(client, corrupted)
        assert result["reviewer"]["response"]["verdict"] == "APPROVE"
        assert result["final_status"] == "rejected" and result["python_validation"]["errors"]


def test_later_revision_cannot_change_the_reviewers_frozen_market_evidence(tmp_path):
    from backend.app.db.raw_observations import RawObservationRepository
    reviewer = ReviewerDouble()
    setup = session(tmp_path, reviewer)
    with TestClient(setup.app) as client:
        arrivals = setup.seed()
        frozen = snapshot(client)
        original = decide(client, frozen)
        setup.now += timedelta(seconds=1)
        Session.quote(RawObservationRepository(setup.app.state.database), 4, 1, receipt=setup.now,
                      correction_of=arrivals[-1].observation_id,
                      correction_evidence="Constructed correction after the saved Stage 3 snapshot")
        result = review(client, original)
        assert result["final_status"] == "approved"
        assert reviewer.calls[0]["snapshot"] == frozen
        assert reviewer.calls[0]["snapshot"]["candle"]["close"] == 19
        assert reviewer.calls[0]["snapshot"]["sma"]["crossover"] == "up"


@pytest.mark.parametrize("table", ["decision_review_claims", "decision_reviews"])
def test_secondary_unique_id_cannot_be_used_to_replace_immutable_review_audit(tmp_path, table):
    setup = session(tmp_path, ReviewerDouble())
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        first = decide(client, frozen)
        completed = review(client, first)
        second = decide(client, frozen)
        service = setup.app.state.reviews
        claim = service._base(service.decisions.repository.get_decision(second["decision_id"]), None)
        if table == "decision_reviews":
            service.repository.claim(claim)
        with setup.app.state.database.connect() as connection:
            connection.execute("PRAGMA recursive_triggers = OFF")
            original = [tuple(row) for row in connection.execute("SELECT * FROM " + table)]
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                if table == "decision_review_claims":
                    connection.execute(
                        "INSERT OR REPLACE INTO decision_review_claims VALUES (?,?,?,?,?)",
                        (second["decision_id"], completed["review_id"], None, claim["created_at"], canonical_json(claim)))
                else:
                    connection.execute(
                        "INSERT OR REPLACE INTO decision_reviews VALUES (?,?,?,?,?)",
                        (claim["review_id"], first["decision_id"], frozen["snapshot_id"],
                         completed["completed_at"], canonical_json(completed)))
            assert [tuple(row) for row in connection.execute("SELECT * FROM " + table)] == original
