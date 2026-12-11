"""Remembered riding habits: proposed by the agent, kept only on the rider's tap, used on later questions. The database
and the model are faked."""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import memory_store, ride_store as store
from api.advisor import context, loop, persistence
from api.advisor.model import Call, Reply
from api.advisor.schemas import MAX_MEMORIES, ChatRequest, Memory
from api.advisor.tools import ToolContext, memory, ride
from api.auth import require_user
from api.service import app
from test_advisor import Scripted, body, says, wants
from test_advisor_persistence import UID, request, seed

SPEED = {"kind": "speed", "text": "Usually rides at about 20 km/h.", "speed_kmh": 20}
HILLS = {"kind": "hills", "text": "Does not like climbs."}


def asks_to_remember(*items):
    calls = wants(*[memory.NAME] * len(items))
    calls.calls = [Call(memory.NAME, item, f"m{n}") for n, item in enumerate(items)]
    return calls


def propose(*items, turn_id="turn-1", message="I ride at 20 km/h."):
    """One whole saved turn in which the agent proposes the items."""
    turn = persistence.begin(UID, request(turn_id=turn_id, message=message))
    answer = loop.run(turn["request"], Scripted(asks_to_remember(*items), says("Tap Remember to keep it.")), [memory.tool],
                      lambda event: None)
    return persistence.complete(turn, answer, [], 1)


def kept():
    return memory_store.list_memories(UID)["memories"]


def test_a_proposal_is_shown_but_not_kept(database):
    seed()
    answer = propose(SPEED)
    assert answer["memory"] == [SPEED] and kept() == []
    assert store.get_ride(UID, "ride-1")["messages"][-1]["memory"] == [SPEED]      # the card survives a reload


def test_remember_keeps_what_the_saved_answer_proposed(database):
    seed()
    propose(SPEED, HILLS)
    result = memory_store.remember(UID, "ride-1", "turn-1")["memories"]
    assert [(m["kind"], m["id"]) for m in result] == [("speed", "turn-1-0"), ("hills", "turn-1-1")]
    assert memory_store.remember(UID, "ride-1", "turn-1")["memories"][0]["kind"] == "speed" and len(kept()) == 2   # twice is once


def test_a_new_speed_replaces_the_old_one(database):
    seed()
    propose(SPEED)
    memory_store.remember(UID, "ride-1", "turn-1")
    propose({"kind": "speed", "text": "Now rides at 25 km/h.", "speed_kmh": 25}, turn_id="turn-2")
    memory_store.remember(UID, "ride-1", "turn-2")
    assert [(m["text"], m["speed_kmh"]) for m in kept()] == [("Now rides at 25 km/h.", 25)]


def test_the_next_question_gets_the_habits_and_the_speed(database):
    seed()
    propose(SPEED)
    memory_store.remember(UID, "ride-1", "turn-1")
    turn = persistence.begin(UID, request(turn_id="turn-2"))
    chat = turn["request"]
    assert chat.memories == [Memory(**SPEED)] and ride.speed(ToolContext(chat, 0)) == 20
    _, contents = context.build(chat)
    assert "Habits the rider asked you to remember:\n- Usually rides at about 20 km/h." in contents[-1].parts[-2].text
    start, end = ride.window({}, ToolContext(chat, 0))
    assert round((end - start).total_seconds() / 60) == round(chat.route.selected_summary.distance_m / 1000 / 20 * 60)


@pytest.mark.parametrize("text, speed", [
    ("Usually rides at about 20 km/h.", 20), ("Cruises at 12 mph.", 19.3), ("一般每小时骑12公里左右。", 12),
])
def test_the_speed_is_read_from_the_sentence_when_the_model_leaves_it_out(text, speed):
    result = memory.tool.run({"kind": "speed", "text": text}, ToolContext(ChatRequest(**body()), 0))
    assert result.proposal == {"kind": "speed", "text": text, "speed_kmh": speed}


def test_without_memories_nothing_changes():
    chat = ChatRequest(**body())
    assert ride.speed(ToolContext(chat, 0)) == ride.SPEED_KMH
    assert "remember:" not in context.build(chat)[1][-1].parts[-2].text


def test_what_is_already_kept_is_not_proposed_again():
    chat = ChatRequest(**body(memories=[SPEED]))
    result = memory.tool.run(SPEED, ToolContext(chat, 0))
    assert result.ok and result.proposal is None and result.data["status"] == "already_remembered"


@pytest.mark.parametrize("args", [
    {"kind": "health", "text": "Has asthma."},                    # not a kind that can be kept
    {"kind": "speed", "text": "Rides fast."},                     # no number
    {"kind": "speed", "text": "Rides very fast.", "speed_kmh": 90},
    {"kind": "bike", "text": "x" * 201},
    {"kind": "bike", "text": "   "},
])
def test_only_short_riding_habits_can_be_proposed(args):
    result = memory.tool.run(args, ToolContext(ChatRequest(**body()), 0))
    assert not result.ok and result.proposal is None


def test_nothing_proposed_means_nothing_to_remember(database):
    seed()
    turn = persistence.begin(UID, request())
    persistence.complete(turn, {"text": "Fine."}, [], 1)
    for turn_id in ("turn-1", "turn-never"):
        with pytest.raises(HTTPException) as missing:
            memory_store.remember(UID, "ride-1", turn_id)
        assert missing.value.status_code == 404


def test_a_full_memory_asks_to_delete_first(database):
    seed()
    database.data[f"users/{UID}"] = {"memories": [{"kind": "bike", "text": f"Bike {n}", "id": f"id-{n}"} for n in range(MAX_MEMORIES)]}
    propose(HILLS)
    with pytest.raises(HTTPException) as full:
        memory_store.remember(UID, "ride-1", "turn-1")
    assert full.value.status_code == 409 and len(kept()) == MAX_MEMORIES


def test_endpoints_keep_each_rider_to_their_own(database):
    seed()
    propose(SPEED, HILLS)
    client = TestClient(app)
    assert client.put("/users/me/memories/turn-1", json={"ride_id": "ride-1", "text": "Injected"}).status_code == 422
    assert client.put("/users/me/memories/turn-1", json={"ride_id": "ride-1"}).status_code == 200
    app.dependency_overrides[require_user] = lambda: {"uid": "other-user"}
    assert client.get("/users/me/memories").json() == {"memories": []}
    assert client.put("/users/me/memories/turn-1", json={"ride_id": "ride-1"}).status_code == 404
    assert client.delete("/users/me/memories/turn-1-0").status_code == 200
    app.dependency_overrides[require_user] = lambda: {"uid": UID}
    left = client.delete("/users/me/memories/turn-1-0").json()["memories"]
    assert [m["id"] for m in left] == ["turn-1-1"]
    assert client.delete("/users/me/memories").json() == {"memories": []}


def test_clearing_rides_keeps_memories_and_deleting_the_account_removes_them(database):
    seed()
    propose(SPEED)
    memory_store.remember(UID, "ride-1", "turn-1")
    store.sync_user({"uid": UID})
    store.delete_all(UID)
    assert len(kept()) == 1
    store.delete_user(UID)
    assert database.data[f"users/{UID}"] == {"deleted": True}
    with pytest.raises(HTTPException) as gone:
        kept()
    assert gone.value.status_code == 410


def test_memories_cannot_come_from_the_browser():
    sent = {**request().model_dump(mode="json"), "memories": [SPEED]}
    assert TestClient(app).post("/advisor/chat", json=sent).status_code == 422


def test_advice_is_given_the_riding_time_at_the_riders_speed():
    from google.genai import types
    from api.advisor.tools import Tool, ToolResult
    topics = [Tool(types.FunctionDeclaration(name=f"get_{t}", description=t), lambda args, ctx: ToolResult(data={}, summary="ok"),
                   key=t, starting="…", topic=t) for t in ("weather", "sunset", "elevation")]
    chat = ChatRequest(**body(memories=[SPEED]))
    minutes = round(chat.route.selected_summary.distance_m / 1000 / 20 * 60)
    reply = Reply(text=json.dumps({"summary": f"Go: about {minutes} min at 20 km/h.", "weather": "Mild.", "sunset": "Light.",
                                   "elevation": "Flat."}))
    model = Scripted(wants("get_weather", "get_sunset", "get_elevation"), reply)
    answer = loop.run(chat, model, topics, lambda event: None)
    assert answer["text"] == f"Go: about {minutes} min at 20 km/h."      # not rejected as an invented number
    assert f'"Riding time": "{minutes} min at 20 km/h"' in model.seen[-1]["contents"][-1].parts[-1].text


def test_ride_advice_carries_the_proposal_too(monkeypatch):
    from api.advisor.tools import Tool, ToolResult
    from google.genai import types
    topics = [Tool(types.FunctionDeclaration(name=f"get_{t}", description=t), lambda args, ctx: ToolResult(data={}, summary="ok"),
                   key=t, starting="…", topic=t) for t in ("weather", "sunset", "elevation")]
    calls = asks_to_remember(HILLS)
    calls.calls += [Call("get_weather", {}, "w"), Call("get_sunset", {}, "s")]
    advice = Reply(text=json.dumps({"summary": "Go.", "weather": "Mild.", "sunset": "Light.", "elevation": "Flat.",
                                    "remember": "Tap Remember below to keep it."}))
    answer = loop.run(ChatRequest(**body()), Scripted(calls, advice), [*topics, memory.tool], lambda event: None)
    assert answer["memory"] == [HILLS] and len(answer["recommendations"]) == 3
    assert answer["text"] == "Go. Tap Remember below to keep it."        # asked for on its own, so it cannot be left out
