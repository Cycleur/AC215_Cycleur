"""The advisor with a scripted model and fake tools: no Gemini, no network."""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from api.advisor import loop
from api.advisor.model import Call, MockModel, Reply
from api.advisor.schemas import ChatRequest
from api.advisor.tools import Tool, ToolResult
from api.routers import advisor as router_module
from api.service import app

client = TestClient(app)
EXAMPLE = Path(__file__).with_name("advisor_request.json")   # the example request, kept with the tests


def body(**changes):
    data = json.loads(EXAMPLE.read_text())
    data.update(changes)
    return data


class Scripted:
    """Replays the given replies and records what it was shown."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def generate(self, system, contents, declarations, timeout_s, schema=None):
        self.seen.append({"system": system, "contents": list(contents), "tools": [d.name for d in declarations]})
        reply = self.replies.pop(0)
        return reply


def wants(*names):
    parts = [types.Part(function_call=types.FunctionCall(name=n, args={}, id=n)) for n in names]
    return Reply(calls=[Call(n, {}, n) for n in names], content=types.Content(role="model", parts=parts))


def says(text):
    return Reply(text=text, content=types.Content(role="model", parts=[types.Part(text=text)]))


def fake_tool(name, run=None, timeout_s=5):
    run = run or (lambda args, ctx: ToolResult(data={"ok": name}, summary=f"{name} done", sources=[{"chunk_id": name}]))
    return Tool(types.FunctionDeclaration(name=name, description=name, parameters={"type": "object", "properties": {}}),
                run, key=name, starting=f"{name}…", timeout_s=timeout_s)


def run(model, tools):
    events = []
    answer = loop.run(ChatRequest(**body()), model, tools, events.append)
    return answer, events


def test_answers_directly_without_tools():
    model = Scripted(says("Yes."))
    answer, events = run(model, [fake_tool("a")])
    assert answer == {"type": "answer", "text": "Yes."}
    assert [e["key"] for e in events] == ["think", "think"] and events[-1]["live"] is False


def test_runs_tools_and_feeds_results_back():
    model = Scripted(wants("a", "b"), says("Done."))
    answer, events = run(model, [fake_tool("a"), fake_tool("b")])
    assert answer["text"] == "Done." and answer["sources"] == [{"chunk_id": "a"}, {"chunk_id": "b"}]
    responses = [p.function_response for p in model.seen[1]["contents"][-1].parts]
    assert [(r.name, r.response) for r in responses] == [("a", {"ok": "a"}), ("b", {"ok": "b"})]
    assert model.seen[1]["contents"][-2].parts[0].function_call.name == "a"     # the model's own turn is kept
    assert [(e["key"], e["live"]) for e in events if e["key"] != "think"] == [("a", True), ("b", True), ("a", False), ("b", False)]


def test_history_reaches_the_model():
    model = Scripted(says("ok"))
    run(model, [])
    texts = [p.text for c in model.seen[0]["contents"] for p in c.parts]
    assert "Which of the three is the flattest?" in texts and texts[-1] == body()["message"]
    assert model.seen[0]["contents"][1].role == "model"


@pytest.mark.parametrize("broken", [lambda args, ctx: 1 / 0, lambda args, ctx: time.sleep(2)])
def test_a_failing_or_slow_tool_does_not_fail_the_turn(broken):
    model = Scripted(wants("a"), says("Still answering."))
    answer, events = run(model, [fake_tool("a", run=broken, timeout_s=0.2)])
    assert answer["text"] == "Still answering."
    sent = model.seen[1]["contents"][-1].parts[0].function_response.response
    assert sent["error"]["code"] in ("failed", "timeout") and "ZeroDivision" not in json.dumps(sent)


@pytest.mark.parametrize("broken,error_type", [(lambda args, ctx: 1 / 0, "ZeroDivisionError"),
                                               (lambda args, ctx: time.sleep(2), "Timeout")])
def test_a_failing_or_slow_tool_is_logged_for_monitoring(broken, error_type, capsys):
    # the cycleur_advisor_tool_failures metric counts these lines, so a slow source must show up as well
    run(Scripted(wants("a"), says("ok")), [fake_tool("a", run=broken, timeout_s=0.2)])
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [(e["tool"], e["error_type"]) for e in lines if e["event"] == "advisor_tool_failed"] == [("a", error_type)]


def test_unknown_tool_is_reported_to_the_model():
    model = Scripted(wants("nope"), says("ok"))
    run(model, [])
    assert model.seen[1]["contents"][-1].parts[0].function_response.response["error"]["code"] == "unknown_tool"


def test_every_call_gets_a_response_even_beyond_the_limit():
    model = Scripted(wants(*["a"] * (loop.MAX_CALLS_PER_ROUND + 2)), says("ok"))
    run(model, [fake_tool("a")])
    responses = [p.function_response.response for p in model.seen[1]["contents"][-1].parts]
    assert len(responses) == loop.MAX_CALLS_PER_ROUND + 2
    assert [r.get("error", {}).get("code") for r in responses].count("too_many_calls") == 2


def test_model_failure_after_the_deadline_is_a_timeout(monkeypatch):
    monkeypatch.setenv("ADVISOR_BUDGET_S", "0.05")

    class Slow:
        def generate(self, *args, **kwargs):
            time.sleep(0.1)
            raise ConnectionError("read timed out")

    with pytest.raises(loop.AdvisorTimeout):
        run(Slow(), [])


def test_last_round_gets_no_tools_so_the_loop_ends():
    model = Scripted(*[wants("a")] * loop.MAX_ROUNDS, says("Enough."))
    answer, _ = run(model, [fake_tool("a")])
    assert answer["text"] == "Enough." and model.seen[-1]["tools"] == []


def test_time_budget(monkeypatch):
    monkeypatch.setenv("ADVISOR_BUDGET_S", "0")
    with pytest.raises(loop.AdvisorTimeout):
        run(Scripted(says("late")), [])


def lines(response):
    return [json.loads(line) for line in response.text.splitlines()]


def saved_body(**changes):
    original = body()
    return {"v": 2, "message": original["message"], "turn_id": original["turn_id"],
            "ride_id": original["ride_id"], "route_version_id": "version-1", "client": original["client"], **changes}


@pytest.fixture
def stored_endpoint(monkeypatch):
    monkeypatch.setattr(router_module, "TOOLS", [fake_tool("library")])
    monkeypatch.setattr(router_module.persistence, "begin", lambda uid, request: {
        "request": ChatRequest.model_validate(body()), "public": request})
    monkeypatch.setattr(router_module.persistence, "complete", lambda turn, answer, steps, seconds: answer)
    monkeypatch.setattr(router_module.persistence, "fail", lambda turn: None)


def test_endpoint_streams_steps_then_one_answer(monkeypatch, stored_endpoint):
    monkeypatch.setattr(router_module, "default_model", MockModel)
    response = client.post("/advisor/chat", json=saved_body())
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson")
    events = lines(response)
    assert [e["type"] for e in events][-1] == "answer" and sum(e["type"] in ("answer", "error") for e in events) == 1
    assert all(e["type"] == "step" for e in events[:-1])


def test_endpoint_reports_failures_without_internals(monkeypatch, stored_endpoint):
    class Boom:
        def generate(self, *args, **kwargs):
            raise RuntimeError("secret project id in a stack trace")

    monkeypatch.setattr(router_module, "default_model", Boom)
    events = lines(client.post("/advisor/chat", json=saved_body()))
    assert events[-1] == {"type": "error", "status": 502, "detail": "The assistant could not answer. Please try again."}


def test_log_has_no_message_text_or_coordinates(monkeypatch, capsys, stored_endpoint):
    monkeypatch.setattr(router_module, "default_model", MockModel)
    client.post("/advisor/chat", json=saved_body())
    out = capsys.readouterr().out
    assert '"event": "advisor_turn"' in out and "I get cold easily" not in out and "-71.0" not in out and "42.3" not in out


def long_history():
    return [{"role": "user", "text": "hi"}] * 13


@pytest.mark.parametrize("change", [
    {"v": 1}, {"message": "   "}, {"history": long_history()}, {"extra": 1},
    {"client": {"now": "2026-11-27T15:10:00", "tz": "America/New_York"}},
    {"client": {"now": "2026-11-27T15:10:00-05:00", "tz": "Mars/Olympus"}},
])
def test_bad_requests_are_rejected(change):
    assert client.post("/advisor/chat", json=saved_body(**change)).status_code == 422


@pytest.mark.parametrize("field,value", [
    ("state", "planned"), ("selected", "shortest-ish"), ("selected_geometry", [[0, 0]] * 101),
    ("selected_geometry", [[42.36, -171.0], [42.35, -171.1]]),
])
def test_bad_routes_are_rejected(field, value):
    data = body()
    data["route"][field] = value
    with pytest.raises(ValueError):
        ChatRequest.model_validate(data)
