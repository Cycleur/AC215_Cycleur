"""A message typed before a route is ticked: preference_parser.get_triage (offline, fake_llm) and POST /route/stream with
triage, a wish sent back, and a shorter or longer set."""
import json

import pytest

from api import fake_llm, loops, preference_parser, road_graph, route_search, routing
from api.schemas import DimensionWeight, Preference, Triage, TriageResult
from tests.test_route import BODY, client, stream_events, toy  # noqa: F401  (toy is a fixture)

SHADE = Preference(weights=[DimensionWeight(dimension="tree_canopy", reason="shade", weight=1.0)])


def triage(text, earlier_text="", earlier=None, ask=fake_llm.fake_ask):
    return preference_parser.get_triage(text, earlier_text, earlier, ask=ask)


# ---------- preference_parser.get_triage ----------

def test_a_question_is_only_a_question():
    for text in ("Will it rain tomorrow?", "明天会下雨吗？", "Do I need a helmet?"):
        result = triage(text)
        assert result.triage.intent == "question" and result.triage.weights == [] and not result.used_fallback


def test_a_wish_without_routes_comes_from_the_message_alone():
    result = triage("a shady ride along the river")
    assert result.triage.intent == "wish" and not result.triage.builds_on
    assert {w.dimension for w in result.triage.weights} == {"tree_canopy", "water_access"}


def test_a_wish_worded_as_a_question_is_still_a_wish():
    assert triage("Can you find a way by the river?").triage.intent == "wish"


def test_a_question_about_the_route_ridden_names_what_it_needs_the_route_for():
    for text, topic in (("What about the weather today?", "weather"), ("Will it rain tomorrow?", "weather"),
                        ("When is the sunset?", "sunset"), ("How long will it take?", "time"),
                        ("明天会下雨吗？", "weather"), ("Do I need a helmet?", "none")):
        assert triage(text).triage.route_topic == topic, text
    assert triage("a shady ride along the river").triage.route_topic == "none"
    assert "T7. route_topic" in preference_parser.TRIAGE_INSTRUCTION


def test_with_routes_on_the_map_a_change_builds_on_the_earlier_wish():
    result = triage("more water, a bit shorter", "shady ride", SHADE).triage
    assert result.intent == "wish" and result.builds_on and result.length == "shorter"
    assert {w.dimension for w in result.weights} == {"tree_canopy", "water_access"}        # the earlier shade stays


def test_with_routes_on_the_map_a_ride_of_its_own_drops_the_earlier_wish():
    result = triage("a quiet ride through parks", "shady ride", SHADE).triage
    assert result.intent == "wish" and not result.builds_on
    assert [w.dimension for w in result.weights] == ["grassland"]


def test_more_of_what_is_at_full_weight_already_counts_for_more():
    earlier = Preference(weights=[DimensionWeight(dimension="water_access", reason="river", weight=1.0),
                                  DimensionWeight(dimension="tree_canopy", reason="shade", weight=1.0)])
    weights = {w.dimension: w.weight for w in triage("even more water than these", "river and shade", earlier).triage.weights}
    assert weights == {"water_access": 1.0, "tree_canopy": 0.7}          # preference_parser.EMPHASIS


def test_nothing_on_the_map_means_nothing_to_build_on():
    def ask(prompt, instruction, schema):
        return json.dumps({"intent": "wish", "builds_on": True, "weights": [], "length": "shorter"})
    assert not triage("shorter", ask=ask).triage.builds_on


def test_no_valid_answer_is_a_wish_with_no_weights():
    def ask(prompt, instruction, schema):
        raise ConnectionError("Vertex is down")
    result = triage("a shady ride", ask=ask)
    assert result.used_fallback and result.triage == Triage(intent="wish")


def test_the_prompt_shows_the_earlier_wish_only_when_there_is_one():
    alone = preference_parser.build_triage_prompt("shady ride", "", Preference())
    assert "Earlier wish: none" in alone and alone.endswith("User description:\nshady ride")
    built = preference_parser.build_triage_prompt("more water", "shady ride", SHADE)
    assert "Earlier weights JSON: " in built and "tree_canopy +1.0" in built and built.endswith("User description:\nmore water")


# ---------- a shorter or longer set ----------

def test_a_shorter_or_longer_set_changes_the_limits_of_the_set_on_the_map():
    request = routing.RouteRequest.model_validate({**BODY, "max_detour": 0.4, "max_extra_m": 3000})
    shorter, longer = routing.with_length(request, "shorter"), routing.with_length(request, "longer")
    assert (shorter.max_detour, shorter.max_extra_m) == (0.2, 1500.0)
    assert (longer.max_detour, longer.max_extra_m) == (0.64, 4800.0)
    assert routing.with_length(request, "same") is request
    plain = routing.RouteRequest.model_validate(BODY)                    # the defaults are where it starts from
    assert routing.with_length(plain, "shorter").max_detour == route_search.MAX_DETOUR * routing.REPLAN_SHORTER
    wide = routing.RouteRequest.model_validate({**BODY, "max_detour": 1.0, "max_extra_m": 10000})
    assert (routing.with_length(wide, "longer").max_detour, routing.with_length(wide, "longer").max_extra_m) == (1.0, 10000.0)


def test_a_loop_gets_shorter_or_longer_within_the_loop_limits():
    loop = routing.RouteRequest.model_validate({"origin": BODY["origin"], "loop_m": 10000, "region_id": BODY["region_id"]})
    assert routing.with_length(loop, "shorter").loop_m == 8000.0              # whole kilometres, as on the slider
    assert routing.with_length(loop, "longer").loop_m == 13000.0
    far = loop.model_copy(update={"loop_m": loops.MAX_LOOP_M})
    assert routing.with_length(far, "longer").loop_m == loops.MAX_LOOP_M


def test_an_error_in_the_stream_keeps_its_status_and_code():
    status, extra = routing.status_of(road_graph.NoRouteError("No loop of that length.", "no_loop"))
    assert status == 422 and extra["code"] == "no_loop"


# ---------- POST /route/stream ----------

@pytest.fixture
def decided(monkeypatch, toy):  # noqa: F811  (the toy fixture from tests.test_route)
    """get_triage answers with `answer`; get_preference must not be needed once the wish is known. `sent` holds what
    the Model Service was asked (the toy network)."""
    state = {"answer": Triage(intent="wish", weights=SHADE.weights), "calls": [], "sent": toy}

    def get_triage(text, earlier_text, earlier):
        state["calls"].append((text, earlier_text, earlier))
        return TriageResult(triage=state["answer"], attempts=[], used_fallback=False)

    def get_preference(text):
        raise AssertionError("the wish was read twice")

    monkeypatch.setattr(preference_parser, "get_triage", get_triage)
    monkeypatch.setattr(preference_parser, "get_preference", get_preference)
    return state


def test_a_question_ends_the_reply_before_anything_is_scored(decided):
    decided["answer"] = Triage(intent="question")
    events = stream_events({**BODY, "text": "Will it rain?", "triage": True})
    assert [e["type"] for e in events] == ["understood"]
    assert events[0]["intent"] == "question" and events[0]["next"] == "answer"
    assert events[0]["route_topic"] == "none"
    assert decided["sent"] == []                                                     # the Model Service was not asked


def test_a_question_that_needs_a_route_says_so_and_a_wish_never_does(decided):
    decided["answer"] = Triage(intent="question", route_topic="weather")
    events = stream_events({**BODY, "text": "What about the weather?", "triage": True})
    assert events[0]["next"] == "answer" and events[0]["route_topic"] == "weather"
    decided["answer"] = Triage(intent="wish", weights=SHADE.weights, route_topic="weather")
    events = stream_events({**BODY, "text": "shade", "triage": True})
    assert events[0]["next"] == "plan" and events[0]["route_topic"] == "none"


def test_a_change_to_the_routes_on_the_map_with_none_ticked_asks_first(decided):
    decided["answer"] = Triage(intent="wish", builds_on=True, weights=SHADE.weights, length="shorter")
    body = {**BODY, "text": "shorter", "triage": True, "earlier_text": "shady ride", "earlier": SHADE.model_dump()}
    events = stream_events(body)
    assert [e["type"] for e in events] == ["understood"]
    assert events[0]["next"] == "confirm" and events[0]["length"] == "shorter" and events[0]["builds_on"]
    assert decided["calls"][0][1:] == ("shady ride", SHADE)
    assert decided["sent"] == []


def test_a_wish_is_understood_once_and_planned_in_the_same_reply(decided):
    events = stream_events({**BODY, "text": "shady ride", "triage": True})
    types = [e["type"] for e in events]
    assert types[:3] == ["understood", "start", "preference"] and types[-1] == "result"
    assert events[0]["next"] == "plan" and events[0]["weights"][0]["dimension"] == "tree_canopy"
    result = events[-1]
    assert [w["dimension"] for w in result["weights"]] == ["tree_canopy"]
    assert result["planned_with"] == {"max_detour": None, "max_extra_m": None, "loop_m": None}
    assert len(decided["calls"]) == 1


def test_a_wish_sent_back_is_planned_without_reading_the_text_again(decided):
    wish = {**SHADE.model_dump(), "length": "shorter"}
    events = stream_events({**BODY, "text": "shorter", "wish": wish, "max_detour": 0.5})
    assert [e["type"] for e in events][:2] == ["start", "preference"] and events[-1]["type"] == "result"
    assert decided["calls"] == []
    assert events[-1]["planned_with"]["max_detour"] == 0.25               # the limits of a shorter set
    assert events[-1]["max_detour"] <= 0.25


@pytest.mark.usefixtures("toy")
def test_without_triage_the_text_is_planned_as_before():
    events = stream_events({**BODY, "text": "Will it rain?"})
    assert "understood" not in [e["type"] for e in events] and events[-1]["type"] == "result"


def test_one_answer_routes_never_triage(decided):
    response = client.post("/route", json={**BODY, "text": "Will it rain?", "triage": True, "wish": SHADE.model_dump()})
    assert response.status_code == 200 and decided["calls"] == []
    assert response.json()["planned_with"] is not None


def test_with_no_routes_on_the_map_shorter_has_nothing_to_compare_with(decided):
    decided["answer"] = Triage(intent="wish", weights=SHADE.weights, length="shorter")
    events = stream_events({**BODY, "text": "a short shady ride", "triage": True, "max_detour": 0.5})
    assert events[0]["length"] == "same" and events[-1]["planned_with"]["max_detour"] == 0.5
