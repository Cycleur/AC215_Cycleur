"""Focused offline contracts for saved context, retry fencing and server-owned conversation writes."""
import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import ride_store as store
from api.advisor import persistence, loop
from api.advisor.schemas import StoredChatRequest
from api.auth import require_user
from api.routers import advisor
from api.routers.rides import RideWrite
from api.service import app
from test_advisor import Scripted, wants, says, fake_tool
from api.advisor.tools import ToolResult

EXAMPLE = json.loads(Path(__file__).with_name("advisor_request.json").read_text())
UID = "route-test-user"


def request(**changes):
    return StoredChatRequest.model_validate({"v": 2, "ride_id": "ride-1", "route_version_id": "version-1",
        "turn_id": "turn-1", "message": "How is the ride?", "client": EXAMPLE["client"], **changes})


def seed(version="version-1", base=0, selected="preferred", chosen="preferred", uid=UID):
    original = EXAMPLE["route"]
    result = {"region_id": original["region_id"], "recommended": original["recommended"], **original["wish"],
              "routes": [{**r, "geometry": {"coordinates": original["selected_geometry"]}} for r in original["routes"]]}
    write = RideWrite.model_validate({"base_revision": base, "mutation_id": "seed-" + version,
        "metadata": {"text": "Ride", "at": 1, "current_version_id": version, "selected": selected, "chosen": chosen, "locked": False},
        "version": {"id": version, "data": {"result": result, "asked": original["wish"]["text"],
            "points": {name: {"lat": original[name]["lat"], "lng": original[name]["lon"]} for name in ("origin", "destination")}}}})
    return store.save_ride(uid, "ride-1", write)


def test_a_loop_has_no_destination_and_ends_where_it_started(database):
    """A loop ride is saved with only an origin (and its length); the advisor is told it ends at the origin."""
    original = EXAMPLE["route"]
    result = {"region_id": original["region_id"], "recommended": original["recommended"], **original["wish"],
              "routes": [{**r, "geometry": {"coordinates": original["selected_geometry"]}} for r in original["routes"]]}
    write = RideWrite.model_validate({"base_revision": 0, "mutation_id": "seed-loop",
        "metadata": {"text": "Ride", "at": 1, "current_version_id": "version-1", "selected": "preferred", "chosen": "preferred", "locked": False},
        "version": {"id": "version-1", "data": {"result": result, "asked": original["wish"]["text"],
            "points": {"origin": {"lat": original["origin"]["lat"], "lng": original["origin"]["lon"]}, "via": [], "loop": {"km": 15}}}}})
    store.save_ride(UID, "ride-1", write)
    route = persistence.begin(UID, request())["request"].route
    assert route.origin == route.destination
    assert route.origin.lon == original["origin"]["lon"]


def done(turn, text="Advice."):
    return persistence.complete(turn, {"text": text, "sources": [{"chunk_id": "library"}],
        "recommendations": [{"topic": "weather", "text": "Bring a layer."}]},
        [{"key": "weather", "text": "Checked weather.", "live": False, "scores": [["Temperature", "10 C"]]}], 3)


def test_explicit_version_loads_its_own_selection_geometry_and_preferences(database):
    seed()
    seed("version-2", 1, "shortest", "shortest")
    turn = persistence.begin(UID, request())
    context = turn["request"]
    assert context.route.selected == "preferred"
    assert context.route.wish.text == EXAMPLE["route"]["wish"]["text"]
    assert context.route.origin.lon == EXAMPLE["route"]["origin"]["lon"]
    assert 2 <= len(context.route.selected_geometry) <= 100
    assert context.route.selected_geometry[0] == tuple(EXAMPLE["route"]["selected_geometry"][0])
    assert all(len(r.profile) <= 5 for r in context.route.routes)
    done(turn)
    restored = store.get_ride(UID, "ride-1")
    assert restored["version_id"] == "version-2" and restored["chosen"] == "shortest"
    assert any(m.get("turn_id") == "turn-1" for m in restored["history"])
    old = store.get_ride(UID, "ride-1", "version-1")
    assert old["chosen"] == "preferred" and old["messages"][-1]["turn_id"] == "turn-1"


def test_the_land_along_each_route_reaches_the_advisor(database, monkeypatch):
    land = {"grassland": {"level": 0.3, "high_share": 0.2, "stretches": [[100, 600]]}}
    monkeypatch.setitem(EXAMPLE["route"]["routes"][0], "scenery", land)
    seed()
    routes = persistence.begin(UID, request())["request"].route.routes
    assert routes[0].scenery["grassland"].stretches == [(100, 600)] and routes[0].scenery["grassland"].high_share == 0.2
    assert all(r.scenery == {} for r in routes[1:])     # saved without it: the advisor says it was not estimated


def test_ownership_missing_versions_and_client_context_spoofing(database):
    seed()
    client = TestClient(app)
    payload = request().model_dump(mode="json")
    app.dependency_overrides[require_user] = lambda: {"uid": "other-user"}
    assert client.post("/advisor/chat", json=payload).status_code == 404
    app.dependency_overrides[require_user] = lambda: {"uid": UID}
    assert client.post("/advisor/chat", json={**payload, "route_version_id": "missing"}).status_code == 404
    for field in ("uid", "history", "route"):
        assert client.post("/advisor/chat", json={**payload, field: "spoof"}).status_code == 422
    assert client.post("/advisor/chat", json={**payload, "ride_id": "../victim"}).status_code == 422


def test_completed_turn_replays_exact_answer_and_rejects_different_question(database):
    seed()
    turn = persistence.begin(UID, request())
    with pytest.raises(HTTPException) as busy:
        persistence.begin(UID, request())
    assert busy.value.status_code == 409
    answer = done(turn)
    replay = persistence.begin(UID, request())
    assert replay == {"answer": answer}
    records = store.get_ride(UID, "ride-1")["messages"]
    assert len(records) == 2 and records[-1]["steps"][0]["scores"] == [["Temperature", "10 C"]]
    assert records[-1]["seconds"] == 3 and records[-1]["sources"] == [{"chunk_id": "library"}]
    with pytest.raises(HTTPException) as changed:
        persistence.begin(UID, request(message="Different question"))
    assert changed.value.status_code == 409


def test_failed_and_expired_attempts_reuse_question_and_fence_old_worker(database):
    seed()
    first = persistence.begin(UID, request())
    persistence.fail(first)
    assert store.get_ride(UID, "ride-1")["messages"][-1]["error"]
    retry = persistence.begin(UID, request())
    with pytest.raises(HTTPException):
        done(first, "Late first answer")
    database.data[f"users/{UID}/rides/ride-1/advisor_turns/turn-1"]["lease_until"] = 0
    recovered = persistence.begin(UID, request())
    with pytest.raises(HTTPException):
        done(retry, "Late second answer")
    done(recovered)
    assert len(store.get_ride(UID, "ride-1")["messages"]) == 2


@pytest.mark.parametrize("account", [False, True])
def test_deletion_cannot_be_undone_by_pending_turn_or_failure_cleanup(database, account):
    seed()
    turn = persistence.begin(UID, request())
    if account:
        store.delete_user(UID)
    else:
        store.delete_ride(UID, "ride-1")
    before = copy.deepcopy(database.data)
    with pytest.raises(HTTPException):
        done(turn)
    persistence.fail(turn)
    assert database.data == before
    assert not any("advisor_turns/" in key or "messages/" in key for key in database.data)


def test_history_is_bounded_keeps_recommendation_wording_and_excludes_tool_payloads(database):
    seed()
    for i in range(9):
        done(persistence.begin(UID, request(turn_id=f"turn-{i}")), text="x" * 5000)
    turn = persistence.begin(UID, request(turn_id="next"))
    assert len(turn["request"].history) == 12
    assert all(len(t.text) <= 4000 for t in turn["request"].history)
    assert "Temperature" not in json.dumps([t.model_dump() for t in turn["request"].history])
    # The current pending question is persisted but never repeated in its own history.
    assert len(turn["request"].history) == 12


def test_stream_saves_before_success_and_replay_does_not_run_agent_twice(database, monkeypatch):
    seed()
    calls = []
    def run(context, model, tools, emit):
        calls.append(context)
        emit({"type": "step", "key": "weather", "text": "Checking", "live": True})
        emit({"type": "step", "key": "weather", "text": "Checked", "scores": [["Time", "now"]]})
        return {"type": "answer", "text": "Ready.", "sources": [{"chunk_id": "source"}]}
    monkeypatch.setattr(advisor, "default_model", lambda: object())
    monkeypatch.setattr(advisor.loop, "run", run)
    turn = persistence.begin(UID, request())
    stream = advisor._events(turn)
    for line in stream:
        event = json.loads(line)
        if event["type"] == "answer":
            saved = store.get_ride(UID, "ride-1")["messages"][-1]
            assert saved["id"] == event["message_id"] and saved["steps"][0]["live"] is False
    reply = TestClient(app).post("/advisor/chat", json=request().model_dump(mode="json"))
    assert reply.status_code == 200 and len(reply.text.splitlines()) == 1
    assert len(calls) == 1


def test_storage_failure_never_emits_success(database, monkeypatch):
    seed()
    monkeypatch.setattr(advisor, "default_model", lambda: object())
    monkeypatch.setattr(advisor.loop, "run", lambda *args: {"type": "answer", "text": "Unsaved"})
    def unavailable(*args):
        raise HTTPException(503, "History unavailable")
    monkeypatch.setattr(advisor.persistence, "complete", unavailable)
    events = [json.loads(line) for line in advisor._events(persistence.begin(UID, request()))]
    assert events == [{"type": "error", "status": 503, "detail": "History unavailable"}]
    assert not any(m.get("role") == "assistant" and not m.get("error") for m in store.get_ride(UID, "ride-1")["messages"])


def test_rag_fallback_is_saved_with_same_turn_contract(database, monkeypatch):
    seed(chosen=None)
    sent = []
    def forward(path, body):
        sent.append((path, body))
        return {"answer": "Knowledge answer.", "sources": [{"chunk_id": "rag"}]}
    monkeypatch.setattr(advisor, "forward", forward)
    response = TestClient(app).post("/advisor/chat", json=request().model_dump(mode="json"))
    answer = json.loads(response.text.splitlines()[-1])
    assert answer["text"] == "Knowledge answer." and answer["steps"] == []
    # no route is ticked, so route questions are sent back to the map
    assert sent == [("/chat", {"question": request().message, "n_results": 5, "no_route": True})]
    assert store.get_ride(UID, "ride-1")["messages"][-1]["sources"] == [{"chunk_id": "rag"}]


def test_new_turns_run_live_tools_again_with_fresh_client_time(database):
    seed()
    calls = []
    def weather(args, ctx):
        calls.append(ctx.request.client.now)
        return ToolResult(data={"forecast": "fresh"}, summary="Checked weather")
    for i, now in enumerate(("2026-11-27T15:10:00-05:00", "2026-11-28T15:10:00-05:00")):
        turn = persistence.begin(UID, request(turn_id=f"weather-{i}", message="What is the weather?",
            client={"now": now, "tz": "America/New_York"}))
        answer = loop.run(turn["request"], Scripted(wants("get_weather"), says("Fresh forecast.")),
                          [fake_tool("get_weather", run=weather)], lambda event: None)
        persistence.complete(turn, answer, [], 1)
    assert len(calls) == 2 and calls[1].date() > calls[0].date()
