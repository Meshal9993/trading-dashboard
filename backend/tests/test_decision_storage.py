"""Offline storage contracts for immutable decision evidence."""
import sqlite3

import pytest
from pydantic import ValidationError

from backend.app.db.database import Database, SCHEMA
from backend.app.db.decisions import DecisionRepository
from backend.app.db.paper import PAPER_SCHEMA, PNL_SCHEMA
from backend.app.db.raw_observations import RAW_SCHEMA
from backend.app.schemas.decision import DecisionRequest, ProviderDecision, SnapshotRequest


def snapshot():
    return {
        "snapshot_id": "ds_" + "a" * 64,
        "created_at": "2026-12-03T15:00:00+00:00",
        "symbol": "AAPL", "account_id": "live",
        "candle": {"close": 100, "is_complete": True},
    }


def decision(snapshot_id):
    return {
        "decision_id": "3dc2f8ac-70f0-46ad-bd0a-d420a3db7001",
        "snapshot_id": snapshot_id, "created_at": "2026-12-03T15:00:01+00:00",
        "provider": "mock", "model": "deterministic", "status": "valid",
        "action": "HOLD", "quantity": 0, "explanation": "No crossover; account unchanged.",
        "provider_explanation": "Constructed offline answer.",
        "evidence_reference": snapshot_id, "validation_errors": [],
        "provider_output": {"action": "HOLD", "quantity": 0, "explanation": "No crossover."},
    }


@pytest.fixture
def repository(tmp_path):
    database = Database(tmp_path / "isolated-decisions.sqlite3")
    database.initialize()
    repo = DecisionRepository(database)
    with database.connect() as connection:
        repo.insert_snapshot(connection, snapshot())
    repo.insert_decision(decision(snapshot()["snapshot_id"]))
    return repo


def test_initialization_adds_decision_tables_and_preserves_existing_records(tmp_path):
    database = Database(tmp_path / "existing-part42.sqlite3")
    with database.connect() as connection:
        connection.executescript(SCHEMA + RAW_SCHEMA + PAPER_SCHEMA + PNL_SCHEMA)
        connection.execute("UPDATE paper_accounts SET cash_micros = 975000000 WHERE id = 'live'")
        connection.execute(
            """INSERT INTO market_observations VALUES
               ('AAPL','constructed-offline','one','2026-12-03T14:30:00+00:00',
                '2026-12-03T14:31:00+00:00',100,101,99,100,12,0,1)"""
        )
        before = {table: [tuple(row) for row in connection.execute("SELECT * FROM " + table)]
                  for table in ("paper_accounts", "market_observations")}
    database.initialize()
    database.initialize()
    with database.connect() as connection:
        assert {table: [tuple(row) for row in connection.execute("SELECT * FROM " + table)]
                for table in before} == before
        for table in ("decision_snapshots", "ai_decisions"):
            assert connection.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_snapshot_id_retries_are_idempotent_and_conflicts_preserve_original(repository):
    original = snapshot()
    reordered = dict(reversed(list(original.items())))
    with repository.database.connect() as connection:
        assert repository.insert_snapshot(connection, reordered) == original
        assert connection.execute("SELECT count(*) FROM decision_snapshots").fetchone()[0] == 1
    changed = dict(original, candle={"close": 200, "is_complete": True})
    with pytest.raises(ValueError, match="different frozen evidence"):
        with repository.database.connect() as connection:
            repository.insert_snapshot(connection, changed)
    assert repository.get_snapshot(original["snapshot_id"]) == original


def test_frozen_snapshot_and_audit_survive_reinitialization(repository):
    original = snapshot()
    original_decision = repository.get_decision(decision(original["snapshot_id"])["decision_id"])
    detached = repository.get_snapshot(original["snapshot_id"])
    detached["candle"]["close"] = 999
    reopened = Database(repository.database.path)
    reopened.initialize()
    restored = DecisionRepository(reopened)
    assert restored.get_snapshot(original["snapshot_id"]) == original
    assert restored.get_decision(original_decision["decision_id"]) == original_decision
    assert restored.get_snapshot("ds_" + "b" * 64) is None
    assert restored.get_decision("missing") is None


@pytest.mark.parametrize("table", ["decision_snapshots", "ai_decisions"])
@pytest.mark.parametrize("operation", ["UPDATE {table} SET created_at = created_at", "DELETE FROM {table}"])
def test_sql_guards_reject_changes_to_frozen_evidence(repository, table, operation):
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with repository.database.connect() as connection:
            connection.execute(operation.format(table=table))
    with repository.database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM " + table).fetchone()[0] == 1


@pytest.mark.parametrize("table", ["decision_snapshots", "ai_decisions"])
def test_replace_cannot_bypass_immutable_guards_with_recursive_triggers_disabled(repository, table):
    with repository.database.connect() as connection:
        connection.execute("PRAGMA recursive_triggers = OFF")
        original = tuple(connection.execute("SELECT * FROM " + table).fetchone())
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("INSERT OR REPLACE INTO " + table + " SELECT * FROM " + table)
        assert tuple(connection.execute("SELECT * FROM " + table).fetchone()) == original


def test_provider_output_requires_an_exact_action_and_safe_whole_quantity():
    assert ProviderDecision(action="BUY", quantity=1, explanation="Upward crossover.").quantity == 1
    for item in (
        {"action": "buy", "quantity": 1, "explanation": "Wrong case."},
        {"action": "BUY", "quantity": True, "explanation": "Boolean is unsafe."},
        {"action": "HOLD", "quantity": 1, "explanation": "Hold cannot request shares."},
    ):
        with pytest.raises(ValidationError):
            ProviderDecision(**item)


def test_request_contract_rejects_unknown_fields_and_invalid_snapshot_ids():
    with pytest.raises(ValidationError):
        SnapshotRequest(symbol="AAPL", execute=True)
    with pytest.raises(ValidationError):
        DecisionRequest(snapshot_id="not-a-saved-snapshot")
    assert DecisionRequest(snapshot_id=snapshot()["snapshot_id"]).snapshot_id == snapshot()["snapshot_id"]
