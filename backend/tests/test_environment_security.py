"""Configuration checks use disposable files and a noncredential sentinel only."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import run
from backend.app.services.decision_provider import RealProviderConfig, provider_from_environment
from backend.app.services.interaction_providers import interaction_provider
from backend.app.services.review_provider import reviewer_from_environment
from backend.tests.test_ai_interactions import png
from backend.tests.test_decisions import Session, decide, snapshot

SENTINEL = "local-configuration-test-sentinel-not-a-credential"


def private_file(tmp_path, text):
    file = tmp_path / ".env"
    file.write_text(text)
    file.chmod(0o600)
    return file


def test_private_file_loads_into_backend_process_with_mock_defaults_without_printing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for name in run.PROVIDER_NAMES:
        monkeypatch.delenv(name, raising=False)
    file = private_file(tmp_path, '# Backend-only fixture\nOPENAI_API_KEY="' + SENTINEL + '"\n')
    run.load_backend_environment(file)
    assert os.environ["OPENAI_API_KEY"] == SENTINEL
    assert all(os.environ[name] == "mock" for name in run.PROVIDER_NAMES)
    assert not any(name.startswith("VITE_") and value == SENTINEL for name, value in os.environ.items())
    assert provider_from_environment().name == "mock"
    assert interaction_provider("text").name == "mock-text"
    assert interaction_provider("vision").name == "mock-vision"
    assert reviewer_from_environment().name == "mock-reviewer"
    assert SENTINEL not in repr(RealProviderConfig.from_environment())
    assert SENTINEL not in str(capsys.readouterr())


def test_explicit_environment_has_precedence_and_file_values_are_literal(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL)
    monkeypatch.delenv("AI_TEXT_MODEL", raising=False)
    file = private_file(tmp_path, "OPENAI_API_KEY=unused-placeholder\nAI_TEXT_MODEL=${NOT_EXPANDED}\n")
    run.load_backend_environment(file)
    assert os.environ["OPENAI_API_KEY"] == SENTINEL
    assert os.environ["AI_TEXT_MODEL"] == "${NOT_EXPANDED}"


@pytest.mark.parametrize("text", [
    "VITE_OPENAI_API_KEY=" + SENTINEL,
    "OPENAI_API_KEY=" + SENTINEL + "\nOPENAI_API_KEY=duplicate",
    "OPENAI_API_KEY='" + SENTINEL,
    "OPENAI_API_KEY=" + SENTINEL + " contains-whitespace",
    SENTINEL,
])
def test_invalid_configuration_errors_do_not_include_credentials_or_partially_load(tmp_path, monkeypatch, text):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    file = private_file(tmp_path, text)
    with pytest.raises(ValueError) as error:
        run.load_backend_environment(file)
    assert SENTINEL not in str(error.value)
    assert "OPENAI_API_KEY" not in os.environ


def test_world_readable_and_symlinked_secret_files_are_rejected(tmp_path):
    file = private_file(tmp_path, "OPENAI_API_KEY=" + SENTINEL)
    file.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        run.load_backend_environment(file)
    file.chmod(0o600)
    link = tmp_path / "linked.env"
    link.symlink_to(file)
    with pytest.raises(ValueError, match="symbolic"):
        run.load_backend_environment(link)


def test_launcher_keeps_the_key_out_of_server_arguments_and_output(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["backend.run", "--reload", "--port", "8001"])
    monkeypatch.setattr(run, "load_backend_environment", lambda: monkeypatch.setenv("OPENAI_API_KEY", SENTINEL))
    calls = []
    monkeypatch.setattr(run.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    run.main()
    assert calls[0][0] == ("backend.app.main:app",)
    assert calls[0][1]["host"] == "127.0.0.1" and calls[0][1]["port"] == 8001
    assert SENTINEL not in str(calls)
    assert SENTINEL not in str(capsys.readouterr())


def test_api_audits_and_logs_do_not_contain_the_backend_key(tmp_path, monkeypatch, caplog, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL)
    setup = Session(tmp_path / "credential-isolation.sqlite3")
    with TestClient(setup.app) as client:
        setup.seed()
        frozen = snapshot(client)
        analyst = decide(client, frozen)
        image = client.post("/api/vision", json={"snapshot_id": frozen["snapshot_id"], "image_data_url": png(frozen)})
        review = client.post("/api/reviews", json={"decision_id": analyst["decision_id"], "vision_id": image.json()["analysis_id"]})
        chat = client.post("/api/chat", json={"snapshot_id": frozen["snapshot_id"], "question": "What is the SMA signal?",
                                              "decision_id": analyst["decision_id"]})
        for response in (image, review, chat, client.get("/health"), client.get("/api/decisions/" + analyst["decision_id"])):
            assert response.status_code < 400
            assert SENTINEL not in response.text
        with setup.app.state.database.connect() as connection:
            for table in ("decision_snapshots", "ai_decisions", "ai_vision_analyses", "ai_chat_messages",
                          "decision_review_claims", "decision_reviews"):
                assert SENTINEL not in str([tuple(row) for row in connection.execute("SELECT * FROM " + table)])
    assert SENTINEL not in caplog.text
    assert SENTINEL not in str(capsys.readouterr())
