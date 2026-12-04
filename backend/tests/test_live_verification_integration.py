"""Full API verification mode uses HTTP fixtures, not live OpenAI services."""
import json
from uuid import uuid4
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.schemas.bot import BotStartRequest
from backend.app.services.bot import BotFailure
from backend.tests.test_decisions import Session, snapshot, PAPER_TABLES, MARKET_TABLES
from backend.tests.test_ai_interactions import png
from backend.tests.test_bot import Workstation


def test_four_real_adapter_routes_share_quota_and_cannot_start_bot(tmp_path, monkeypatch):
    for role in ('DECISION', 'REVIEWER', 'TEXT', 'VISION'):
        monkeypatch.setenv('AI_' + role + '_PROVIDER', 'openai')
        monkeypatch.setenv('AI_' + role + '_MODEL', 'gpt-6-luna')
    monkeypatch.setenv('LIVE_VERIFICATION_ENABLED', 'true')
    monkeypatch.setenv('LIVE_VERIFICATION_RUN_ID', str(uuid4()))
    monkeypatch.setenv('OPENAI_API_KEY', 'noncredential-integration-fixture')
    calls = []

    def response(request):
        body = json.loads(request.content);calls.append(body)
        answers = []
        for question in body['questions']:
            name = question['name']
            choice = {'action': 'BUY', 'crossover': 'up', 'evidence': 'sufficient',
                      'reason_code': 'supported', 'answer_key': 'sma'}[name]
            answers.append({'type': 'choice', 'name': name, 'choice': choice, 'confidence': 1,
                            'probabilities': [{'value': v['value'], 'probability': int(v['value'] == choice)} for v in question['choices']]})
        return httpx.Response(200, json={'model': 'gpt-6-luna', 'answers': answers, 'usage': {
            'input_tokens': 200, 'output_tokens': 0, 'total_tokens': 200,
            'input_tokens_details': {'cached_tokens': 0, 'cache_write_tokens': 0},
            'output_tokens_details': {'reasoning_tokens': 0}}})

    setup = Session(tmp_path / 'isolated.sqlite3')
    transport = httpx.AsyncClient(transport=httpx.MockTransport(response))
    app = create_app(setup.path, stream_clock=lambda: setup.now, provider_client=transport)
    with TestClient(app) as client:
        setup.seed();app.state.paper.initialize_live()
        frozen = snapshot(client)
        before = setup.tables(PAPER_TABLES + MARKET_TABLES)
        analyst = client.post('/api/decisions', json={'snapshot_id': frozen['snapshot_id']})
        assert analyst.status_code == 201, analyst.text
        vision = client.post('/api/vision', json={'snapshot_id': frozen['snapshot_id'], 'image_data_url': png(frozen)})
        assert vision.status_code == 201, vision.text
        review = client.post('/api/reviews', json={'decision_id': analyst.json()['decision_id'], 'vision_id': vision.json()['analysis_id']})
        assert review.status_code == 201, review.text
        chat = client.post('/api/chat', json={'snapshot_id': frozen['snapshot_id'], 'question': 'Explain the SMA signal'})
        assert chat.status_code == 201, chat.text
        assert len(calls) == 4
        fifth = client.post('/api/decisions', json={'snapshot_id': frozen['snapshot_id']})
        assert fifth.status_code == 503 and len(calls) == 4
        stopped = client.post('/api/bot/start', json={'request_id': str(uuid4())})
        assert stopped.status_code == 409 and stopped.json()['status'] == 'verification_mode'
        assert app.state.live_verification.status()['nonvoice_attempts'] == 4
        assert app.state.feed.enabled is False if hasattr(app.state.feed, 'enabled') else app.state.feed.state == 'disabled'
        assert setup.tables(PAPER_TABLES + MARKET_TABLES) == before


def test_runtime_mode_stops_existing_bot_and_prevents_queue(tmp_path):
    setup = Workstation(tmp_path / 'bot.sqlite3');setup.seed();setup.start()
    gate = SimpleNamespace(enabled=True)
    setup.bot.verification_guard = gate
    setup.bot.execution.verification_guard = gate
    setup.bot.discover_all()
    assert setup.bot.status()['run']['state'] == 'stopped'
    try:
        setup.bot.start(BotStartRequest(request_id=str(uuid4())))
        assert False, 'Verification must prevent automation'
    except BotFailure as error:
        assert error.record['status'] == 'verification_mode'
    assert setup.paper.snapshot('live')['orders'] == []
