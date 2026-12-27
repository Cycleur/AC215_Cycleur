"""Operational usage lines: what they hold, how a request ends, and that nothing about the rider gets in."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api import llm, model_client, usage
from api.advisor.model import GeminiModel
from api.logging import RequestLoggingMiddleware, request_context
from api.schemas import Tile
from api.service import app
from test_model_client import row


def lines(capsys, event=None):
    parsed = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return [line for line in parsed if event is None or line["event"] == event]


@pytest.fixture
def context():
    values = {"request_id": "request-1"}
    token = request_context.set(values)
    yield values
    request_context.reset(token)


class Preference(BaseModel):
    text: str


def gemini(answer):
    def generate_content(**kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))


COUNTS = SimpleNamespace(prompt_token_count=120, candidates_token_count=30, thoughts_token_count=8, cached_content_token_count=None)


def test_a_gemini_call_logs_tokens_and_never_the_words(monkeypatch, capsys, context):
    monkeypatch.setenv("LLM_PROVIDER", "vertex")
    monkeypatch.setattr(llm, "_client", gemini(SimpleNamespace(text="SECRET ANSWER", usage_metadata=COUNTS)))
    assert llm.ask("SECRET QUESTION", "SECRET INSTRUCTION", Preference) == "SECRET ANSWER"
    llm.ask("SECRET QUESTION", "SECRET INSTRUCTION", Preference)
    out = lines(capsys)
    line = out[0]
    assert (line["event"], line["operation"], line["outcome"], line["request_id"], line["log_class"]) == (
        "llm_request", "parse_preference", "success", "request-1", "operational")
    assert (line["prompt_tokens"], line["output_tokens"], line["thinking_tokens"], line["cached_tokens"]) == (120, 30, 8, None)
    assert line["latency_ms"] >= 0 and "SECRET" not in json.dumps(out)
    assert (context["llm_calls"], context["llm_prompt_tokens"], context["llm_output_tokens"]) == (2, 240, 60)


class Limited(Exception):
    code = 429


@pytest.mark.parametrize("error,outcome", [(Limited("quota SECRET"), "rate_limited"), (httpx.ReadTimeout("slow"), "timeout"),
                                           (TimeoutError(), "timeout"), (ValueError("SECRET"), "error")])
def test_a_failed_gemini_call_says_how_it_failed(monkeypatch, capsys, context, error, outcome):
    monkeypatch.setenv("LLM_PROVIDER", "vertex")
    monkeypatch.setattr(llm, "_client", gemini(error))
    with pytest.raises(type(error)):
        llm.ask("question", "instruction", Preference)
    [line] = lines(capsys, "llm_request")
    assert (line["outcome"], line["error_type"], line["severity"]) == (outcome, type(error).__name__, "WARNING")
    assert "SECRET" not in json.dumps(line)


def test_the_mock_provider_reports_no_usage(monkeypatch, capsys, context):
    from api.schemas import Preference as Real
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    llm.ask("a scenic ride", "instruction", Real)
    assert lines(capsys, "llm_request") == [] and "llm_calls" not in context


def test_advisor_calls_are_counted_too(monkeypatch, capsys, context):
    from google import genai
    monkeypatch.setattr(genai, "Client", lambda **kwargs: gemini(
        SimpleNamespace(text="hi", usage_metadata=COUNTS, function_calls=None, candidates=[])))
    monkeypatch.setenv("GCP_PROJECT", "test")
    GeminiModel()._call("gemini-test", "global", "system", [], [], 5)
    [line] = lines(capsys, "llm_request")
    assert (line["operation"], line["model"], line["prompt_tokens"]) == ("advisor_turn", "gemini-test", 120)


@pytest.mark.parametrize("reported,compute,device", [({"device": "cuda", "inference_ms": 12.5}, 12.5, "cuda"), (None, None, None)])
def test_model_inference_reports_compute_when_the_service_does(monkeypatch, capsys, context, reported, compute, device):
    def handler(request):
        ids = json.loads(request.content)["h3_indices"]
        return httpx.Response(200, json={"run_id": "r", "results": [row(i) for i in ids], **({"usage": reported} if reported else {})})
    real = httpx.Client
    monkeypatch.setenv("MODEL_SERVICE_URL", "http://model")
    monkeypatch.setattr(model_client, "auth_headers", lambda url: {})
    monkeypatch.setattr(model_client.httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(handler)))
    model_client.predict([Tile(h3_index="a"), Tile(h3_index="b")])
    [line] = lines(capsys, "model_inference")
    assert (line["cell_count"], line["batch_count"], line["outcome"]) == (2, 1, "success")
    assert (line["compute_ms"], line["device"], context.get("model_compute_ms")) == (compute, device, compute)
    assert context["model_cells"] == 2 and "h3" not in json.dumps(line)


def test_a_field_nobody_listed_is_dropped(capsys, context):
    usage._line("llm_request", "message", None, operation="x", uid="rider", analytics_id="a" * 32, prompt="words")
    [line] = lines(capsys)
    assert not {"uid", "analytics_id", "prompt"} & set(line)


def test_cpu_time_counts_work_once_and_waiting_not_at_all(context):
    with usage.cpu():
        with usage.cpu():
            end = time.thread_time() + 0.05
            while time.thread_time() < end:
                pass
        time.sleep(0.1)
    assert 40 <= context["cpu_ms"] < 100


def test_a_request_line_has_the_outcome_and_the_endpoint_but_no_ids(capsys):
    client = TestClient(app)
    client.get("/")
    client.put("/users/me/privacy", json={})
    client.get("/rides/private-ride-id/versions?limit=0")
    first, second, third = lines(capsys)[-3:]
    assert (first["outcome"], second["outcome"]) == ("success", "client_error")
    assert third["http_path"] == "/rides/{ride_id}/versions" and "private-ride-id" not in json.dumps(third)
    assert all(line["log_class"] == "operational" and line["request_id"] for line in (first, second, third))


@pytest.mark.parametrize("status,recorded,outcome", [
    (200, {}, "success"), (504, {}, "timeout"), (503, {}, "server_error"), (404, {}, "client_error"),
    (200, {"error_type": "X", "stream_status_code": 504}, "timeout"),
    (200, {"error_type": "X", "stream_status_code": 502}, "server_error")])
def test_outcomes_of_plain_and_streamed_answers(capsys, status, recorded, outcome):
    async def answers(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": []})
        request_context.get().update(recorded)
        await send({"type": "http.response.body", "body": b"x"})
    run(answers)
    assert lines(capsys)[-1]["outcome"] == outcome


def test_a_stream_the_rider_closed_is_cancelled(capsys):
    async def stops_early(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"x", "more_body": True})
    run(stops_early)
    assert lines(capsys)[-1]["outcome"] == "cancelled"


def run(inner):
    async def send(message):
        pass
    scope = {"type": "http", "method": "POST", "path": "/plan", "headers": []}
    asyncio.run(RequestLoggingMiddleware(inner)(scope, None, send))
