"""Waypoints and loops: rides through points, and a loop from one point and a length (api/loops.py, route_search.prepare_through,
route_search.prepare_loop, route_search.search)."""
import random

import h3
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import loops, model_client, preference_parser, road_graph, route_search
from api.road_graph import Graph, NoRouteError
from api.routing import Coordinate, RoutePlanRequest
from api.schemas import DIMENSION_NAMES, AgentResult, DimensionWeight, Preference, TileScore
from api.service import app
from tests.graphs import streets

client = TestClient(app)
CANOPY = DIMENSION_NAMES.index("tree_canopy")


def build(nodes, edges, lengths=None) -> Graph:
    """A graph from node positions (lon, lat) and edges (a, b). lengths: metres (default: the distance between the nodes)."""
    lon, lat = np.array([n[0] for n in nodes]), np.array([n[1] for n in nodes])
    kx, ky = road_graph.metres_per_degree(float(lat.mean()))
    u, v = np.array([a for a, _ in edges]), np.array([b for _, b in edges])
    length = np.hypot((lon[u] - lon[v]) * kx, (lat[u] - lat[v]) * ky) if lengths is None else np.array(lengths, dtype=float)
    cells = [[h3.latlng_to_cell((lat[a] + lat[b]) / 2, (lon[a] + lon[b]) / 2, 10)] for a, b in edges]
    coords = [[lon[a], lat[a], lon[b], lat[b]] for a, b in edges]
    return Graph(lon, lat, u, v, length.astype(float), cells, coords)


# Three corridors between S (0) and V (2): the top one (nodes 1, edges 0-1, 2000 m), one 83 m below it (node 3, edges 2-3,
# 2100 m) and one 3.3 km away (node 4, edges 4-5, 2400 m).
LADDER = build([(-71.10, 42.350), (-71.09, 42.350), (-71.08, 42.350), (-71.09, 42.3515), (-71.09, 42.380)],
               [(0, 1), (1, 2), (0, 3), (3, 2), (0, 4), (4, 2)], [1000, 1000, 1050, 1050, 1200, 1200])
S, V = (-71.10, 42.350), (-71.08, 42.350)


def ladder_ride(anchors=(0, 2, 0)):
    g = LADDER
    network = road_graph.Network(g, np.arange(g.m), keep=anchors)
    pricer = loops.Pricer(g, np.arange(g.m)).for_anchors(anchors)
    return network, pricer, loops.ride_path(network, g, g.length, anchors, pricer)


def test_the_way_back_of_a_loop_takes_another_corridor_than_the_one_next_to_the_way_out():
    _, pricer, made = ladder_ride()
    (nodes, edges), legs = made
    assert legs == [[0, 1], [5, 4]] and nodes == [0, 1, 2, 4, 0] and edges == [0, 1, 5, 4]       # not the corridor 83 m away (2, 3)
    close, roundness = loops.shape(LADDER, pricer, legs, nodes)
    assert close == 0.0 and roundness > 0


def test_without_the_penalty_the_way_back_is_the_way_out(monkeypatch):
    network, pricer, _ = ladder_ride()
    plain = lambda cost, a, b: network.path(cost, a, b)
    assert plain(LADDER.length, 2, 0) == ([2, 1, 0], [1, 0])
    out_and_back = [[0, 1], [1, 0]]
    close, roundness = loops.shape(LADDER, pricer, out_and_back, [0, 1, 2, 1, 0])
    assert close == 1.0 and roundness == pytest.approx(0.0, abs=1e-9)


def test_only_the_very_same_road_is_priced_when_the_reach_is_short(monkeypatch):
    monkeypatch.setattr(loops, "LEG_REACH_M", 50.0)             # the corridor 83 m away is out of reach: the way back takes it
    _, pricer, made = ladder_ride()
    (nodes, edges), legs = made
    assert edges == [0, 1, 3, 2]
    assert loops.shape(LADDER, pricer, legs, nodes)[0] == 1.0     # ... and it runs within CLOSE_M of the way out


def test_the_roads_near_the_points_where_the_legs_meet_are_free(monkeypatch):
    g = LADDER
    pricer = loops.Pricer(g, np.arange(g.m)).for_anchors((0, 2, 0))
    factor = pricer.factor([0])
    assert factor[0] == pytest.approx(loops.LEG_FACTOR) and factor[1] == 1.0 and factor[5] == 1.0
    monkeypatch.setattr(loops, "FREE_ZONE_M", 500.0)                      # the middle of road 0 is 411 m from node 1
    assert loops.Pricer(g, np.arange(g.m)).for_anchors((1, 2, 1)).factor([0])[0] == 1.0


def test_a_ride_through_a_via_point_keeps_the_legs_of_the_plain_routes_when_they_do_not_meet():
    g = LADDER
    prep = route_search.prepare_through(g, [S, (-71.09, 42.350), V])                        # S -> node 1 -> V along the top corridor
    assert prep.anchors == (0, 1, 2) and prep.base_nodes == [0, 1, 2] and prep.base_length == 2000
    assert prep.base_legs == ((0,), (1,)) and prep.base_shape[0] == 0.0 and prep.base_shape[1] is None


def test_trim_cuts_a_road_ridden_and_at_once_ridden_back():
    edges, nodes, legs = loops.trim([0, 4, 4, 1], [0, 1, 4, 1, 2], [0, 0, 1, 1])
    assert edges == [0, 1] and nodes == [0, 1, 2] and legs == [0, 1]


def test_a_ride_turns_round_at_a_stop_but_goes_on_through_a_corner_no_one_chose():
    # A square 0-1-2-3, 1 km a side, with a dead end 1-4 of 300 m
    g = streets([(0, 1), (1, 2), (2, 3), (3, 0), (1, 4)], at=[(0, 0), (1000, 0), (1000, 1000), (0, 1000), (1300, 0)])
    roads = np.arange(g.m)

    def ride(anchors, stops, graph=g):
        network = road_graph.Network(graph, roads, keep=anchors)
        return loops.ride_path(network, graph, graph.length, anchors, loops.Pricer(graph, roads, anchors), stops)

    assert ride((0, 4, 2, 0), True)[0] == ([0, 1, 4, 1, 2, 3, 0], [0, 4, 4, 1, 2, 3])
    assert ride((0, 4, 2, 0), False) == (([0, 1, 2, 3, 0], [0, 1, 2, 3]), [[0], [1], [2, 3]])  # the dead end is cut
    closed = streets([(0, 1), (1, 2), (2, 3), (3, 0), (1, 4)], [(0, 1, 1, "no")], at=[(0, 0), (1000, 0), (1000, 1000), (0, 1000), (1300, 0)])
    assert ride((0, 4, 2, 0), False, closed) is None                                           # the turn this leaves is not allowed


def test_prepare_through_makes_a_loop_that_returns_by_another_road():
    prep = route_search.prepare_through(LADDER, [S, V, S])
    assert prep.s == prep.t == 0 and prep.anchors == (0, 2, 0)
    assert prep.base_nodes == [0, 1, 2, 4, 0] and prep.base_length == 4400
    assert prep.max_detour == pytest.approx(2000 / 4400)                              # the caps work on the base loop
    assert set(prep.base_edges) <= set(prep.allowed.tolist())
    assert prep.rides == () and len(prep.cells) > 0


def test_search_through_points_goes_through_every_point_and_back():
    prep = route_search.prepare_through(LADDER, [S, V, S], max_detour=1.0, max_extra_m=10000)
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    for row, i in enumerate(prep.cells):
        X[row, CANOPY] = 1.0 if LADDER.cell_list[i] == LADDER.cell_list[LADDER.cells[2][0]] else 0.0       # canopy on the middle corridor
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = 1.0
    result = route_search.search(LADDER, prep, X, w, add_alternatives=True)
    assert result.shortest.edges == prep.base_edges
    for c in [result.shortest, *result.options.values(), *result.candidates]:
        assert c.nodes[0] == c.nodes[-1] == 0 and 2 in c.nodes                            # out to V and back to the start
        assert c.close is not None and 0.0 <= c.close <= 1.0
    assert all(c.close <= loops.MAX_CLOSE for c in result.options.values())          # a ride that runs along itself is not offered


def test_a_ride_through_points_is_not_a_route_from_s_to_t():
    with pytest.raises(NoRouteError) as err:
        route_search.prepare_through(LADDER, [S, (-70.0, 42.35), V])
    assert err.value.code == "too_far_from_road" and err.value.info["which"] == "via" and err.value.info["index"] == 1


# A loop from a length

def grid(n=31, step_m=300.0):
    """n x n roads, step_m apart, around (-71.1, 42.35); returns (graph, centre node)."""
    kx, ky = road_graph.metres_per_degree(42.35)
    nodes = [(-71.1 + (i - n // 2) * step_m / kx, 42.35 + (j - n // 2) * step_m / ky) for i in range(n) for j in range(n)]
    edges = [(i * n + j, (i + di) * n + j + dj) for i in range(n) for j in range(n) for di, dj in ((0, 1), (1, 0))
             if i + di < n and j + dj < n]
    return build(nodes, edges), (n // 2) * n + n // 2


def test_a_loop_from_a_length_has_the_asked_length_and_a_round_shape():
    g, centre = grid()
    start = (g.lon[centre], g.lat[centre])
    prep = route_search.prepare_loop(g, start, 12000.0)
    assert len(prep.rides) == loops.HEADINGS and all(r[0] == r[-1] == centre and len(r) == loops.LOOP_VIA + 2 for r in prep.rides)
    assert prep.s == prep.t == centre and prep.base_nodes[0] == prep.base_nodes[-1] == centre
    assert abs(prep.base_length / 12000 - 1) <= loops.LOOP_TOLERANCE
    close, roundness = prep.base_shape
    assert close <= loops.MAX_CLOSE and roundness >= loops.MIN_ROUNDNESS
    kx, ky = g.kx, g.ky
    inside = np.hypot((g.lon[g.u[prep.allowed]] - g.lon[centre]) * kx, (g.lat[g.u[prep.allowed]] - g.lat[centre]) * ky)
    assert inside.max() <= loops.search_radius(12000.0) + 1e-6                            # the disk the loop may wander in


def test_the_options_of_a_loop_are_loops_of_about_the_asked_length_that_differ():
    g, centre = grid()
    prep = route_search.prepare_loop(g, (g.lon[centre], g.lat[centre]), 12000.0)
    X = np.random.default_rng(0).random((len(prep.cells), len(DIMENSION_NAMES)))
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = 1.0
    result = route_search.search(g, prep, X, w, add_alternatives=True)
    assert 1 <= len(result.options) <= route_search.WANTED_OPTIONS
    routes = [result.shortest, *result.options.values()]
    for c in routes:
        assert c.nodes[0] == c.nodes[-1] == centre and abs(c.length_m / 12000 - 1) <= loops.LOOP_TOLERANCE
    for i, a in enumerate(routes):
        for b in routes[i + 1:]:
            assert route_search._overlap(g, a, b) < route_search.MAX_OVERLAP                # three different directions
    # without a preference the options are the roundest loops of the other directions
    none = route_search.search(g, prep, X, np.zeros(len(DIMENSION_NAMES)), add_alternatives=True)
    assert none.shortest.edges == prep.base_edges and 1 <= len(none.options) <= route_search.WANTED_OPTIONS
    assert all(c.nodes[0] == c.nodes[-1] == centre and c.roundness >= loops.MIN_ROUNDNESS for c in none.options.values())


def test_the_base_loop_does_not_depend_on_the_preference():
    g, centre = grid()
    start = (g.lon[centre], g.lat[centre])
    a, b = route_search.prepare_loop(g, start, 12000.0), route_search.prepare_loop(g, start, 12000.0)
    assert a.base_edges == b.base_edges and a.rides == b.rides


def test_a_start_where_no_direction_gives_a_loop_of_the_length_has_no_loop():
    g, centre = grid(n=9)                          # a 2.4 km square: a loop of 20 km does not fit, every direction gives a shorter one
    with pytest.raises(NoRouteError) as err:
        route_search.prepare_loop(g, (g.lon[centre], g.lat[centre]), 20000.0)
    assert err.value.code == "no_loop" and err.value.info["closest_m"] < 20000 * (1 - loops.LOOP_TOLERANCE)


def test_a_start_off_the_roads_has_no_loop():
    g, _ = grid(n=9)
    with pytest.raises(NoRouteError) as err:
        route_search.prepare_loop(g, (-70.0, 42.35), 8000.0)
    assert err.value.code == "too_far_from_road"


# The request

def test_the_request_says_which_kind_of_ride_it_is():
    o, d, v = Coordinate(lat=42.35, lon=-71.1), Coordinate(lat=42.36, lon=-71.09), Coordinate(lat=42.355, lon=-71.095)
    assert RoutePlanRequest(origin=o, destination=d, region_id="r").points() is None                     # a plain ride
    assert RoutePlanRequest(origin=o, destination=d, via=[v], region_id="r").points() == [(o.lon, o.lat), (v.lon, v.lat), (d.lon, d.lat)]
    assert RoutePlanRequest(origin=o, via=[v], region_id="r").points() == [(o.lon, o.lat), (v.lon, v.lat), (o.lon, o.lat)]   # a loop
    assert RoutePlanRequest(origin=o, loop_m=10000, region_id="r").points() is None
    for bad in ({}, {"destination": d, "loop_m": 10000}, {"via": [v], "loop_m": 10000}, {"loop_m": 100}, {"via": [v] * 4}):
        with pytest.raises(ValidationError):
            RoutePlanRequest(origin=o, region_id="r", **bad)


def test_the_real_boston_graph_plans_loops_and_rides_through_points(monkeypatch):
    def predict(tiles, on_batch=None):
        rng = random.Random(0)
        return [TileScore(h3_index=t.h3_index, scores={name: rng.random() for name in DIMENSION_NAMES}) for t in tiles]

    monkeypatch.setattr(preference_parser, "get_preference", lambda text: AgentResult(
        preference=Preference(weights=[DimensionWeight(dimension="tree_canopy", reason="shade", weight=1.0)], must_have=[]),
        attempts=[], used_fallback=False))
    monkeypatch.setattr(model_client, "predict", predict)
    common = {"text": "shade", "score_source": "live", "region_id": "city_ma_boston_big"}
    origin = {"lon": -71.1190, "lat": 42.3736}
    for body in ({"origin": origin, "loop_m": 8000},
                 {"origin": origin, "via": [{"lon": -71.0900, "lat": 42.3700}, {"lon": -71.0750, "lat": 42.3600}]},
                 {"origin": origin, "destination": {"lon": -71.0655, "lat": 42.3550}, "via": [{"lon": -71.0900, "lat": 42.3800}]}):
        response = client.post("/route", json=body | common)
        assert response.status_code == 200, response.text
        data = response.json()
        routes = data["routes"]
        assert routes[0]["kind"] == "shortest" and all(r["close_to_self"] is not None for r in routes)
        if "destination" not in body:           # a loop ends where it began
            assert all(r["geometry"]["coordinates"][0] == r["geometry"]["coordinates"][-1] for r in routes)
            assert all(r["roundness"] is not None for r in routes)
        assert all(r["detour"] <= data["max_detour"] + 1e-6 for r in routes)
        plan = client.post("/route/plan", json=body | {"region_id": common["region_id"]})
        assert plan.status_code == 200 and plan.json()["shortest"]["distance_m"] == routes[0]["distance_m"]


# A destination where the origin is

START = {"lat": 42.3736, "lon": -71.1097}


def _ride(**extra):
    return {"origin": START, "region_id": "city_ma_boston_big", **extra}


def test_a_destination_at_the_origin_with_a_length_or_stops_is_a_loop():
    near = {"lat": START["lat"] + 0.0002, "lon": START["lon"]}             # 22 m away
    assert RoutePlanRequest(**_ride(destination=near, loop_m=8000)).destination is None
    through = RoutePlanRequest(**_ride(destination=START, via=[{"lat": 42.38, "lon": -71.10}]))
    assert through.destination is None and through.points()[0] == through.points()[-1]
    with pytest.raises(ValidationError):                                    # a real destination and a length stay at odds
        RoutePlanRequest(**_ride(destination={"lat": 42.38, "lon": -71.10}, loop_m=8000))


@pytest.mark.parametrize("path", ["/route", "/route/plan", "/route/stream", "/route/prescore"])
@pytest.mark.parametrize("extra", [{"destination": START}, {"via": [START]}])
def test_a_ride_that_goes_nowhere_asks_for_a_length(path, extra):
    response = client.post(path, json=_ride(**extra))
    assert response.status_code == 422 and response.json()["code"] == "need_loop_length"
