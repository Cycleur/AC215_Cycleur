"""Changing a chosen route with a follow-up message: route_search.refine on a toy street, and POST /route/refine."""
import json

import h3
import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import model_client, network, preference_parser, ride_scores, route_search, routing, yardstick
from api.route_search import CannotRefine
from api.road_graph import Graph
from api.schemas import DIMENSION_NAMES, AgentResult, DimensionWeight, FollowUp, FollowUpResult, Preference, TileScore
from api.service import app
from tests.graphs import ToyNetwork

client = TestClient(app)
CANOPY = DIMENSION_NAMES.index("tree_canopy")
REFERENCE = np.full((20, len(DIMENSION_NAMES)), 0.5)
REFERENCE[:, CANOPY] = np.linspace(0.0, 1.0, 20)

# A street from S (node 0) to T (node 4) in four blocks of 200 m with little shade. Around the second block a small loop of
# 2 x 110 m under trees (node 5); around the second and third blocks a long arc of 2 x 300 m through a wood (node 6).
DX, DY = 0.0024, 0.0018                     # about 200 m east, 200 m north
LON0, LAT0 = -71.10, 42.35
XY = [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (1.5, 0.45), (2, 1.5)]
EDGES = [(0, 1, 200, 0.2), (1, 2, 200, 0.2), (2, 3, 200, 0.2), (3, 4, 200, 0.2),
         (1, 5, 110, 0.8), (5, 2, 110, 0.8), (1, 6, 300, 1.0), (6, 3, 300, 1.0)]
S, T = (LON0, LAT0), (LON0 + 4 * DX, LAT0)


def street() -> tuple[Graph, list]:
    lon = np.array([LON0 + x * DX for x, _ in XY])
    lat = np.array([LAT0 + y * DY for _, y in XY])
    u, v = np.array([e[0] for e in EDGES]), np.array([e[1] for e in EDGES])
    cells = [[h3.latlng_to_cell((lat[a] + lat[b]) / 2, (lon[a] + lon[b]) / 2, 11)] for a, b, _, _ in EDGES]
    coords = [[lon[a], lat[a], lon[b], lat[b]] for a, b, _, _ in EDGES]
    graph = Graph(lon, lat, u, v, np.array([e[2] for e in EDGES], dtype=float), cells, coords)
    canopy = {c[0]: e[3] for c, e in zip(cells, EDGES)}
    return graph, canopy


def scores(graph, prep, canopy) -> np.ndarray:
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    X[:, CANOPY] = [canopy[graph.cell_list[i]] for i in prep.cells]
    return X


SHADE = np.array([1.0 if name == "tree_canopy" else 0.0 for name in DIMENSION_NAMES])


@pytest.fixture
def ride():
    graph, canopy = street()
    prep = route_search.prepare(graph, S, T, 0.5)            # the ride's own limit: 1200 m
    line = graph.route_coords([0, 1, 2, 3, 4], [0, 1, 2, 3])   # the chosen route: straight along the street
    return graph, prep, scores(graph, prep, canopy), line


def nodes(route) -> list:
    return list(route.nodes)


def test_the_chosen_route_is_found_again_from_its_line(ride):
    graph, prep, X, line = ride
    edge_mis = route_search._measure(graph, prep, X, SHADE, [], REFERENCE)[2]
    original = route_search.original_route(graph, prep, line, edge_mis)
    assert nodes(original) == [0, 1, 2, 3, 4] and original.length_m == 800
    with pytest.raises(CannotRefine):                         # a line elsewhere is not this ride's route
        route_search.original_route(graph, prep, [[LON0, LAT0 + 0.01], [LON0 + 0.01, LAT0 + 0.01]], edge_mis)


def test_by_default_only_a_small_change_fits_and_it_is_the_one_option(ride):
    graph, prep, X, line = ride
    result = route_search.refine(graph, prep, X, SHADE, line, reference=REFERENCE)
    assert result.limit_m == pytest.approx(920)                # 15 % over the original's 800 m
    assert list(result.options) == ["balanced"] and nodes(result.options["balanced"]) == [0, 1, 5, 2, 3, 4]
    assert result.recommended == "balanced" and result.options["balanced"].match > result.original.match


def test_a_longer_way_allowed_gives_a_small_and_a_bigger_change(ride):
    graph, prep, X, line = ride
    result = route_search.refine(graph, prep, X, SHADE, line, reference=REFERENCE, length="longer")
    assert nodes(result.options["efficient"]) == [0, 1, 5, 2, 3, 4]         # leaves the street for 220 m
    assert nodes(result.options["preferred"]) == [0, 1, 6, 3, 4]            # ... and for 600 m, under more trees
    assert result.options["preferred"].match > result.options["efficient"].match > result.original.match
    assert result.recommended == "efficient"
    assert result.changed_m[id(result.options["efficient"])] == 220 and result.changed_m[id(result.options["preferred"])] == 600


def test_the_small_change_keeps_much_of_the_original_while_the_bigger_one_may_leave_it():
    from types import SimpleNamespace as Route
    options_of = route_search.refine_options
    original = Route(match=0.50, length_m=10000)
    # A near-new route that fits best, one that fits a little better but replaces nearly all of the original, and two
    # that keep most of it. `changed` is the metres of each that leave the original.
    best, swap, tweak, small = Route(match=0.70, length_m=10500), Route(match=0.62, length_m=9800), Route(match=0.56, length_m=10100), Route(match=0.53, length_m=10000)
    changed = {id(best): 10000, id(swap): 9600, id(tweak): 3000, id(small): 800}
    # swap keeps 2 % of the original: never the small change. Of the two that keep it, small gains half of tweak's gain and
    # leaves 8 % of the original.
    assert options_of(original, [best, swap, tweak, small], changed) == {"efficient": small, "preferred": best}
    small.match = 0.52                                         # now a third of tweak's gain (under 0.4): tweak is the small change
    assert options_of(original, [best, swap, tweak, small], changed)["efficient"] is tweak
    small.match, changed[id(small)] = 0.53, 300                # it gains enough but leaves only 3 % (under 5 %): tweak
    assert options_of(original, [best, swap, tweak, small], changed)["efficient"] is tweak
    changed[id(tweak)] = 400                                   # none leaves 5 %: the one leaving the original least
    assert options_of(original, [best, swap, tweak, small], changed)["efficient"] is small
    assert route_search.refine_options(original, [best, swap], changed) == {"balanced": best}
    assert route_search.refine_options(original, [], changed) == {}


def test_nothing_changes_when_no_way_nearby_fits_better(ride):
    graph, prep, X, line = ride
    shade_avoided = -SHADE                                     # the street has the least shade already
    result = route_search.refine(graph, prep, X, shade_avoided, line, reference=REFERENCE, length="longer")
    assert result.options == {} and result.recommended == "shortest"


def test_shorter_keeps_to_routes_shorter_than_the_original(ride):
    graph, prep, X, _ = ride
    arc = graph.route_coords([0, 1, 6, 3, 4], [0, 6, 7, 3])                 # chosen: the long arc (1000 m)
    result = route_search.refine(graph, prep, X, SHADE, arc, reference=REFERENCE, length="shorter")
    assert result.limit_m == pytest.approx(970)
    assert result.options and all(c.length_m < 970 for c in result.options.values())


# A longer street (six blocks of 200 m from node 0 to node 6) with a short way round under trees at the second block (node 7)
# and another at the fifth (node 8). Each route found takes one; joining puts both into the original.
XY2 = [(k, 0) for k in range(7)] + [(1.5, 0.45), (4.5, 0.45)]
EDGES2 = [(k, k + 1, 200, 0.2) for k in range(6)] + [(1, 7, 110, 0.8), (7, 2, 110, 0.8), (4, 8, 110, 0.8), (8, 5, 110, 0.8)]


def two_ways_round():
    lon = np.array([LON0 + x * DX for x, _ in XY2])
    lat = np.array([LAT0 + y * DY for _, y in XY2])
    u, v = np.array([e[0] for e in EDGES2]), np.array([e[1] for e in EDGES2])
    cells = [[h3.latlng_to_cell((lat[a] + lat[b]) / 2, (lon[a] + lon[b]) / 2, 11)] for a, b, _, _ in EDGES2]
    graph = Graph(lon, lat, u, v, np.array([e[2] for e in EDGES2], dtype=float), cells, [[lon[a], lat[a], lon[b], lat[b]] for a, b, _, _ in EDGES2])
    prep = route_search.prepare(graph, (LON0, LAT0), (LON0 + 6 * DX, LAT0), 0.5)
    canopy = {c[0]: e[3] for c, e in zip(cells, EDGES2)}
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    X[:, CANOPY] = [canopy[graph.cell_list[i]] for i in prep.cells]
    return graph, prep, route_search._measure(graph, prep, X, SHADE, [], REFERENCE)[2]


def test_the_departures_that_gain_are_joined():
    graph, prep, edge_mis = two_ways_round()
    original = route_search._candidate(graph, ([0, 1, 2, 3, 4, 5, 6], [0, 1, 2, 3, 4, 5]), edge_mis)
    first = ([0, 1, 7, 2, 3, 4, 5, 6], [[0, 6, 7, 2, 3, 4, 5]])            # round at the second block
    second = ([0, 1, 2, 3, 4, 8, 5, 6], [[0, 1, 2, 3, 8, 9, 5]])           # round at the fifth
    departures = route_search._departures(graph, edge_mis, (original.nodes, [original.edges]), [first, second, second])
    assert sorted((d.first, d.last, d.edges, round(d.d_length)) for d in departures) == [(1, 2, (6, 7), 20), (4, 5, (8, 9), 20)]
    joined = route_search._joined(graph, original, [original.edges], [first, second], edge_mis, 1240.0)
    both = [(nodes, edges, legs) for nodes, edges, legs in joined if edges == [0, 6, 7, 2, 3, 8, 9, 5]]
    assert both and both[0][0] == [0, 1, 7, 2, 3, 4, 8, 5, 6] and both[0][2] == [[0, 6, 7, 2, 3, 8, 9, 5]]
    assert route_search._candidate(graph, both[0][:2], edge_mis).match > max(
        route_search._candidate(graph, (nodes, legs[0]), edge_mis).match for nodes, legs in (first, second))
    alone = route_search._joined(graph, original, [original.edges], [first, second], edge_mis, 1230.0)
    assert alone and all(len(edges) == 7 for _, edges, _ in alone)          # within the limit: one way round at a time


def test_a_loop_from_a_length_cannot_be_changed(ride):
    graph, prep, X, line = ride
    prep.rides = ((0,),)
    with pytest.raises(CannotRefine):
        route_search.refine(graph, prep, X, SHADE, line, reference=REFERENCE)


# POST /route/refine

REGION = "city_ma_boston_big"
POINTS = {"origin": {"lon": S[0], "lat": S[1]}, "destination": {"lon": T[0], "lat": T[1]}, "region_id": REGION, "max_detour": 0.5}
EARLIER = {"weights": [{"dimension": "tree_canopy", "reason": "shade", "weight": 1.0}], "must_have": []}


def followup(intent="refine", weight=1.0, length="same", unsupported=()):
    weights = [DimensionWeight(dimension="tree_canopy", reason="shade", weight=weight)] if intent == "refine" else []
    return FollowUpResult(followup=FollowUp(intent=intent, weights=weights, length=length, unsupported=list(unsupported)),
                          attempts=[], used_fallback=False)


@pytest.fixture
def api(monkeypatch):
    """Serve the toy street as the region's network, score its cells with a fake model, and answer follow-ups with
    `answer`."""
    graph, canopy = street()
    sent, answer = [], {"value": followup(length="longer")}

    def predict(tiles, on_batch=None):
        sent.append(len(tiles))
        rows = [TileScore(h3_index=t.h3_index, scores={**dict.fromkeys(DIMENSION_NAMES, 0.5), "tree_canopy": canopy[t.h3_index]}) for t in tiles]
        if on_batch:
            on_batch(rows)
        return rows

    monkeypatch.setattr(network, "of_region", lambda region_id: ToyNetwork(graph))
    monkeypatch.setattr(yardstick, "current", lambda: REFERENCE)
    monkeypatch.setattr(model_client, "predict", predict)
    monkeypatch.setattr(preference_parser, "get_followup", lambda text, earlier_text, earlier: answer["value"])
    monkeypatch.setattr(preference_parser, "get_preference", lambda text: AgentResult(
        preference=Preference.model_validate(EARLIER), attempts=[], used_fallback=False))
    routing.clear_prepared()
    ride_scores.clear()
    line = graph.route_coords([0, 1, 2, 3, 4], [0, 1, 2, 3])
    return {"sent": sent, "answer": answer, "body": {**POINTS, "text": "more trees, a longer way is fine", "earlier_text": "shady ride",
                                                      "earlier": EARLIER, "route": {"coordinates": line}, "ride_id": "ride-1"}}


def refine_events(body):
    with client.stream("POST", "/route/refine", json=body) as response:
        assert response.status_code == 200
        return [json.loads(line) for line in response.iter_lines() if line]


def test_a_question_is_only_understood(api):
    api["answer"]["value"] = followup("question")
    events = refine_events(api["body"])
    assert [e["type"] for e in events] == ["understood"] and events[0]["intent"] == "question"
    assert api["sent"] == []                                  # nothing scored, nothing searched


def test_a_change_answers_with_the_original_and_the_changed_routes(api):
    events = refine_events(api["body"])
    assert [e["type"] for e in events] == ["understood", "cells", "result"]
    understood, cells, result = events
    assert understood["intent"] == "refine" and understood["length"] == "longer"
    assert len(cells["values"]) == len(EDGES)
    assert [r["kind"] for r in result["routes"]] == ["shortest", "efficient", "preferred"]
    assert result["routes"][0]["distance_m"] == 800 and result["routes"][0]["detour"] == 0
    assert result["routes"][1]["detour"] == pytest.approx(0.025)             # measured from the original route
    assert result["refine"]["reason"] == "changed" and result["refine"]["original_m"] == 800
    assert result["recommended"] == "efficient" and result["improved"]


def test_the_same_wish_again_changes_nothing(api):
    api["answer"]["value"] = followup(length="same")
    result = refine_events(api["body"])[-1]
    assert [r["kind"] for r in result["routes"]] == ["shortest"] and result["refine"]["reason"] == "same_wish"


def test_only_unsupported_wishes_are_said_so(api):
    api["answer"]["value"] = followup(unsupported=["hills"])
    result = refine_events(api["body"])[-1]
    assert result["refine"]["reason"] == "unsupported" and result["refine"]["unsupported"] == ["hills"]


def test_live_scores_are_kept_for_the_ride_and_reused(api):
    live = {**POINTS, "text": "shady ride", "score_source": "live", "ride_id": "ride-1"}
    with client.stream("POST", "/route/stream", json=live) as response:
        list(response.iter_lines())
    asked = list(api["sent"])
    events = refine_events({**api["body"], "score_source": "live"})
    assert events[-1]["type"] == "result" and api["sent"] == asked           # the kept scores: nothing scored again


def test_live_scores_no_longer_kept_ask_to_plan_again(api):
    events = refine_events({**api["body"], "score_source": "live", "ride_id": "ride-unknown"})
    assert events[-1]["type"] == "error" and events[-1]["status"] == 409 and events[-1]["code"] == "scores_expired"


def test_a_route_off_the_ride_cannot_be_changed(api):
    body = {**api["body"], "route": {"coordinates": [[LON0, LAT0 + 0.01], [LON0 + 0.01, LAT0 + 0.01]]}}
    events = refine_events(body)
    assert events[-1]["type"] == "error" and events[-1]["status"] == 422 and events[-1]["code"] == "cannot_refine"


def test_a_message_or_a_photo_is_needed(api):
    assert client.post("/route/refine", json={**api["body"], "text": " "}).status_code == 422
    assert client.post("/route/refine", json={**api["body"], "image": "data:image/gif;base64,R0lGOD"}).status_code == 422


def test_a_used_prepare_is_kept_longer(monkeypatch, api):
    now = [1000.0]
    monkeypatch.setattr(routing.time, "monotonic", lambda: now[0])
    request = routing.RoutePlanRequest(**POINTS)
    routing.prepare(request)
    for _ in range(3):                                    # used every 10 minutes: never older than PREPARED_KEEP_S
        now[0] += 600
        routing.prepare(request)
        assert routing._prepared[routing.prepare_key(request)][0] == now[0]
