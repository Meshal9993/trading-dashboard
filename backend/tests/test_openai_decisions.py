"""Decisions adapter wire contracts use HTTP doubles only, never credentials."""
import asyncio
import base64
import json
from copy import deepcopy

import httpx
import pytest

from backend.app.services.decision_provider import (
    ProviderInvalidOutput, ProviderTimeout, ProviderUnavailable, RealProviderConfig,
    RealProviderDisabled, provider_from_environment,
)
from backend.app.services.interaction_providers import interaction_provider
from backend.app.services.openai_decisions import (
    ENDPOINT, MAX_INPUT_BOUND, OUTPUT_TOKEN_BOUND, OpenAIDecisionProvider,
)
from backend.app.services.review_provider import reviewer_from_environment

SENTINEL = "noncredential-test-sentinel"
PNG = "data:image/png;base64," + base64.b64encode(
    b"\x89PNG\r\n\x1a\ncontrolled-offline-image-bytes").decode("ascii")


class Guard:
    enabled = True

    def __init__(self, enabled=True):
        self.enabled, self.reservations, self.completions = enabled, [], []

    def reserve(self, role, model, input_bound, output_limit, kind="nonvoice"):
        self.reservations.append((role, model, input_bound, output_limit, kind))
        return "request-1"

    def finish(self, request_id, status, usage=None, cost=None):
        self.completions.append((request_id, status, usage))


def snapshot():
    return {"snapshot_id": "ds_" + "a" * 64, "symbol": "AAPL", "order_quantity": 4,
            "sma": {"crossover": "up"}, "candle": {"close": 100},
            "account": {"cash_micros": 1_000_000_000, "shares": 0}}


def context():
    frozen = snapshot()
    return {"snapshot": frozen,
            "analyst": {"snapshot_id": frozen["snapshot_id"], "decision_id": "4fde4773-37fb-48d4-a7f3-4bdc0d8920bb",
                        "action": "BUY", "quantity": 4},
            "evidence": {"image_data_url": PNG, "vision": {"status": "valid"}}}


def response(payload, selected=None):
    selected = selected or {}
    answers = []
    for question in payload["questions"]:
        choice = selected.get(question["name"], question["choices"][0]["value"])
        answers.append({"type": "choice", "name": question["name"], "choice": choice, "confidence": 1,
                        "probabilities": [{"value": item["value"], "probability": int(item["value"] == choice)}
                                          for item in question["choices"]]})
    return {"model": "gpt-6-luna", "answers": answers,
            "usage": {"input_tokens": 80, "input_tokens_details": {"cached_tokens": 10, "cache_write_tokens": 0},
                      "output_tokens": 30, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 110}}


def factory(role, guard, client):
    if role == "analyst":
        return provider_from_environment({"AI_DECISION_PROVIDER": "openai", "OPENAI_API_KEY": SENTINEL},
                                         guard=guard, client=client)
    if role == "reviewer":
        return reviewer_from_environment({"AI_REVIEWER_PROVIDER": "openai", "OPENAI_API_KEY": SENTINEL},
                                         guard=guard, client=client)
    return interaction_provider(role, {"AI_" + role.upper() + "_PROVIDER": "openai", "OPENAI_API_KEY": SENTINEL},
                                guard=guard, client=client)


async def call(provider, role):
    if role == "analyst":
        return await provider.decide(snapshot())
    if role == "reviewer":
        return await provider.review(context())
    if role == "vision":
        return await provider.analyze(snapshot(), PNG)
    return await provider.answer({"topic_refs": {"summary": "summary:saved-snapshot"}, "verified_facts": {}},
                                 "Summarize this saved snapshot")


@pytest.mark.parametrize("role,names", [
    ("analyst", {"action"}), ("reviewer", {"reason_code"}),
    ("text", {"answer_key"}), ("vision", {"action", "crossover", "evidence"}),
])
def test_each_role_uses_named_decisions_choices_and_allowlisted_results(role, names):
    guard, requests = Guard(), []

    def handler(request):
        requests.append(request)
        payload = json.loads(request.content)
        assert request.method == "POST" and str(request.url) == ENDPOINT
        assert request.headers["authorization"] == "Bearer " + SENTINEL
        assert payload["model"] == "gpt-6-luna"
        assert set(payload) == {"model", "input", "questions", "prompt_cache_options"}
        assert payload["prompt_cache_options"] == {"mode": "explicit"}
        assert {item["name"] for item in payload["questions"]} == names
        assert len(payload["input"]) == 1 and payload["input"][0]["role"] == "user"
        parts = payload["input"][0]["content"]
        assert parts[0]["type"] == "input_json"
        if role in ("vision", "reviewer"):
            assert parts[1] == {"type": "input_image", "image_url": PNG}
        else:
            assert len(parts) == 1
        return httpx.Response(200, json=response(payload))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await call(factory(role, guard, client), role)

    reply = asyncio.run(run())
    assert len(requests) == 1
    assert SENTINEL not in json.dumps(reply)
    assert set(reply).isdisjoint({"model", "answers", "usage", "confidence", "probabilities"})
    assert len(guard.reservations) == len(guard.completions) == 1
    assert guard.reservations[0][0:2] == (role, "gpt-6-luna")
    assert 4096 < guard.reservations[0][2] <= MAX_INPUT_BOUND
    assert guard.reservations[0][3:] == (OUTPUT_TOKEN_BOUND, "nonvoice")
    assert guard.completions == [("request-1", "succeeded", {"input_tokens": 80, "output_tokens": 30,
                                                              "cached_input_tokens": 10})]
    if role == "analyst":
        assert reply["action"] == "BUY" and reply["quantity"] == 4
    elif role == "reviewer":
        assert reply["verdict"] == "APPROVE" and reply["reason_code"] == "supported"
        assert all(reply[key] == context()["analyst"][key] for key in ("decision_id", "action", "quantity"))
        assert reply["snapshot_id"] == context()["snapshot"]["snapshot_id"]
    elif role == "text":
        assert reply["evidence_refs"] == ["summary:saved-snapshot"]


@pytest.mark.parametrize("action,quantity", [("BUY", 4), ("SELL", 4), ("HOLD", 0)])
def test_analyst_quantity_is_backend_frozen_for_every_model_category(action, quantity):
    data, original, guard = snapshot(), snapshot(), Guard()

    async def run():
        def handler(request):
            return httpx.Response(200, json=response(json.loads(request.content), {"action": action}))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await factory("analyst", guard, client).decide(data)

    assert asyncio.run(run())["quantity"] == quantity
    assert data == original


@pytest.mark.parametrize("reason", ["supported", "unsupported_signal", "insufficient_cash", "insufficient_position",
                                  "unsafe_quantity", "stale_snapshot", "invalid_proposal", "insufficient_evidence"])
def test_reviewer_derives_verdict_from_reason_and_preserves_exact_context(reason):
    data, original, guard = context(), context(), Guard()

    async def run():
        def handler(request):
            return httpx.Response(200, json=response(json.loads(request.content), {"reason_code": reason}))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await factory("reviewer", guard, client).review(data)

    result = asyncio.run(run())
    assert result["verdict"] == ("APPROVE" if reason == "supported" else "REJECT")
    assert data == original


def corrupt(raw, case):
    item = raw["answers"][0]
    if case == "missing_answer":
        raw["answers"] = []
    elif case == "duplicate_answer":
        raw["answers"].append(deepcopy(item))
    elif case == "extra_answer":
        extra = deepcopy(item)
        extra["name"] = "invented"
        raw["answers"].append(extra)
    elif case == "wrong_name":
        item["name"] = "quantity"
    elif case == "coerced_choice":
        item["choice"] = True
    elif case == "unknown_choice":
        item["choice"] = "EXECUTE"
    elif case == "extra_quantity":
        item["quantity"] = 999
    elif case == "refusal":
        raw["answers"] = [{"type": "refusal", "name": "action", "refusal": "private provider error"}]
    elif case == "missing_confidence":
        del item["confidence"]
    elif case == "bool_confidence":
        item["confidence"] = True
    elif case == "invalid_confidence":
        item["confidence"] = 1.1
    elif case == "duplicate_probability":
        item["probabilities"].append(deepcopy(item["probabilities"][0]))
    elif case == "missing_probability":
        item["probabilities"].pop()
    elif case == "unknown_probability":
        item["probabilities"][0]["value"] = "EXECUTE"
    elif case == "bool_probability":
        item["probabilities"][0]["probability"] = True
    elif case == "probabilities_not_total":
        item["probabilities"][0]["probability"] = 0.5
    elif case == "wrong_model":
        raw["model"] = "another-model"
    elif case == "extra_envelope":
        raw["credentials"] = "private provider error"
    elif case == "missing_usage":
        del raw["usage"]
    elif case == "coerced_tokens":
        raw["usage"]["input_tokens"] = "80"
    elif case == "negative_tokens":
        raw["usage"]["input_tokens"] = -1
    elif case == "too_many_output_tokens":
        raw["usage"].update(output_tokens=257, total_tokens=337)
    elif case == "too_many_input_tokens":
        raw["usage"].update(input_tokens=MAX_INPUT_BOUND + 1, total_tokens=MAX_INPUT_BOUND + 31)
    elif case == "wrong_total":
        raw["usage"]["total_tokens"] = 111
    elif case == "impossible_cached_tokens":
        raw["usage"]["input_tokens_details"]["cached_tokens"] = 81
    elif case == "cache_write":
        raw["usage"]["input_tokens_details"]["cache_write_tokens"] = 1
    elif case == "impossible_reasoning_tokens":
        raw["usage"]["output_tokens_details"]["reasoning_tokens"] = 31
    return raw


@pytest.mark.parametrize("case", [
    "missing_answer", "duplicate_answer", "extra_answer", "wrong_name", "coerced_choice", "unknown_choice",
    "extra_quantity", "refusal", "missing_confidence", "bool_confidence", "invalid_confidence",
    "duplicate_probability", "missing_probability", "unknown_probability", "bool_probability",
    "probabilities_not_total", "wrong_model", "extra_envelope", "missing_usage", "coerced_tokens", "negative_tokens",
    "too_many_output_tokens", "too_many_input_tokens", "wrong_total", "impossible_cached_tokens", "cache_write",
    "impossible_reasoning_tokens",
])
def test_malformed_or_refused_reply_fails_closed_without_returning_provider_body(case):
    guard = Guard()

    async def run():
        def handler(request):
            return httpx.Response(200, json=corrupt(response(json.loads(request.content)), case))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await call(factory("analyst", guard, client), "analyst")

    with pytest.raises(ProviderInvalidOutput) as failure:
        asyncio.run(run())
    assert "private provider error" not in str(failure.value)
    assert guard.completions == [("request-1", "invalid_output", None)]


@pytest.mark.parametrize("body", [b'{"model":"gpt-6-luna","model":"duplicate"}', b'{"number":NaN}',
                                  b"not JSON", b"\xff", b"x" * 65_537])
def test_invalid_json_and_oversized_responses_are_bounded(body):
    guard = Guard()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))) as client:
            return await call(factory("analyst", guard, client), "analyst")

    with pytest.raises(ProviderInvalidOutput):
        asyncio.run(run())
    assert guard.completions == [("request-1", "invalid_output", None)]


@pytest.mark.parametrize("status", [301, 307, 400, 401, 429, 500, 503])
def test_http_errors_are_sanitized_without_redirects_or_retries(status):
    guard, requests = Guard(), []

    def handler(request):
        requests.append(request)
        return httpx.Response(status, headers={"Location": "https://other.invalid/credential-target"},
                              content=b"secret-key private provider error")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            return await call(factory("analyst", guard, client), "analyst")

    with pytest.raises(ProviderUnavailable) as failure:
        asyncio.run(run())
    assert len(requests) == 1
    assert "secret-key" not in str(failure.value) and "private provider error" not in str(failure.value)
    assert guard.completions == [("request-1", "failed", None)]


def test_transport_timeout_is_sanitized_and_releases_reservation_without_retry():
    guard, calls = Guard(), []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("secret-key private provider error", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await call(factory("analyst", guard, client), "analyst")

    with pytest.raises(ProviderTimeout) as failure:
        asyncio.run(run())
    assert len(calls) == 1 and "secret-key" not in str(failure.value)
    assert guard.completions == [("request-1", "timeout", None)]


def test_cancelled_inflight_exchange_finishes_shared_reservation():
    guard = Guard()

    async def run():
        entered = asyncio.Event()

        async def handler(request):
            entered.set()
            await asyncio.Event().wait()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            task = asyncio.create_task(call(factory("analyst", guard, client), "analyst"))
            await asyncio.wait_for(entered.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())
    assert guard.completions == [("request-1", "cancelled", None)]


@pytest.mark.parametrize("role", ["analyst", "reviewer", "text", "vision"])
def test_shared_guard_disabled_prevents_all_role_http_calls(role):
    guard = Guard(enabled=False)

    async def run():
        def forbidden(request):
            pytest.fail("A disabled guard must prevent HTTP")
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            return await call(factory(role, guard, client), role)

    with pytest.raises(RealProviderDisabled):
        asyncio.run(run())
    assert guard.reservations == guard.completions == []


@pytest.mark.parametrize("case", ["oversized", "invalid_json", "bad_quantity", "missing_key", "invalid_png"])
def test_invalid_input_is_rejected_before_reservation_or_http(case):
    guard, data = Guard(), snapshot()
    if case == "oversized":
        data["excess"] = "x" * MAX_INPUT_BOUND
    elif case == "invalid_json":
        data["excess"] = float("nan")
    elif case == "bad_quantity":
        data["order_quantity"] = True

    async def run():
        def forbidden(request):
            pytest.fail("Invalid inputs must not reach HTTP")
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            if case == "missing_key":
                return await OpenAIDecisionProvider(RealProviderConfig(), guard=guard, client=client).decide(data)
            if case == "invalid_png":
                return await factory("vision", guard, client).analyze(data, "data:image/png;base64,not-PNG")
            return await factory("analyst", guard, client).decide(data)

    with pytest.raises(ProviderUnavailable):
        asyncio.run(run())
    assert guard.reservations == guard.completions == []


@pytest.mark.parametrize("config", [RealProviderConfig(model="another-model"),
                                   RealProviderConfig(endpoint="https://other.invalid/v1/decisions"),
                                   RealProviderConfig(timeout_seconds=True), RealProviderConfig(timeout_seconds=31)])
def test_real_adapter_rejects_unsupported_model_endpoint_or_deadline(config):
    with pytest.raises(ValueError):
        OpenAIDecisionProvider(config, guard=Guard())


def test_chat_references_are_derived_only_from_the_selected_context_topic():
    guard = Guard()

    async def run():
        def handler(request):
            return httpx.Response(200, json=response(json.loads(request.content), {"answer_key": "decision"}))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await call(factory("text", guard, client), "text")

    with pytest.raises(ProviderInvalidOutput):
        asyncio.run(run())
