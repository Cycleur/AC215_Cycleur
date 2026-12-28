"""Loops through places (api/place_loops.py) and how route_search uses them: spurs and tails cut, loops where no polygon has
the length, and options that fit the preference at least as well as the polygon loops alone."""
import numpy as np
import pytest

from api import loops, place_loops, road_graph, route_search
from api.road_graph import NoRouteError
from api.schemas import DIMENSION_NAMES
from tests.test_loops import build, grid

CANOPY = DIMENSION_NAMES.index("tree_canopy")
KX, KY = road_graph.metres_per_degree(42.35)


def at(x_m, y_m):
    return (-71.1 + x_m / KX, 42.35 + y_m / KY)


# A 1 km square 0-1-C-2-3 with a tail at its south-east corner: from node 1 up a road (1-A, 600 m), 30 m across (A-B) and
# back down the road beside it (B-C) to C, 30 m along the square from 1.
TAIL = build([at(0, 0), at(1000, 0), at(1000, 1000), at(0, 1000), at(1000, 600), at(1030, 600), at(1030, 0)],
             [(0, 1), (6, 2), (2, 3), (3, 0), (1, 4), (4, 5), (5, 6), (1, 6)])
TAIL_NODES = [0, 1, 4, 5, 6, 2, 3, 0]
TAIL_EDGES = [0, 4, 5, 6, 1, 2, 3]


def test_untail_cuts_a_tail_whose_ends_a_short_road_joins():
    g = TAIL
    assert place_loops.tail_m(g, TAIL_NODES, TAIL_EDGES) > place_loops.MAX_TAIL_M
    roads = place_loops.Roads(g, np.arange(g.m))
    nodes, edges = place_loops.untail(g, roads, TAIL_NODES, TAIL_EDGES)
    assert nodes == [0, 1, 6, 2, 3, 0] and edges == [0, 7, 1, 2, 3]
    assert place_loops.tail_m(g, nodes, edges) == 0.0 and place_loops.tail_cost(g, nodes, edges) == 0.0


def test_untail_keeps_a_tail_when_no_road_joins_its_ends():
    g = TAIL
    without_link = np.arange(g.m - 1)                       # road 1-C is not there
    nodes, edges = place_loops.untail(g, place_loops.Roads(g, without_link), TAIL_NODES, TAIL_EDGES)
    assert nodes == TAIL_NODES and edges == TAIL_EDGES


def test_untail_keeps_a_tail_when_the_turn_after_the_cut_is_not_allowed():
    g = build([at(0, 0), at(1000, 0), at(1000, 1000), at(0, 1000), at(1000, 600), at(1030, 600), at(1030, 0)],
              [(0, 1), (6, 2), (2, 3), (3, 0), (1, 4), (4, 5), (5, 6), (1, 6)])
    g.attributes, g.restrictions = {"way_id": np.arange(g.m)}, ((0, 1, 7, "no"),)          # from 0-1 into the road that joins the ends
    nodes, edges = place_loops.untail(g, place_loops.Roads(g, np.arange(g.m)), TAIL_NODES, TAIL_EDGES)
    assert nodes == TAIL_NODES and edges == TAIL_EDGES


def test_a_loop_ridden_round_a_square_has_no_tail():
    g, centre = grid(n=11)
    prep = route_search.prepare_loop(g, (g.lon[centre], g.lat[centre]), 6000.0)
    assert place_loops.tail_m(g, prep.base_nodes, prep.base_edges) <= place_loops.MAX_TAIL_M
    assert place_loops.doubled(g, prep.base_nodes, prep.base_edges) <= place_loops.MAX_DOUBLED


def test_without_a_preference_the_places_are_spread_out():
    g, centre = grid()
    around = road_graph.Through(road_graph.Network(g, np.arange(g.m), keep=[centre]), g.length, centre, centre)
    pts = place_loops.places(g, centre, np.arange(g.m), np.zeros(g.m), around.cost, 12000.0)
    assert 2 <= len(pts) <= place_loops.N_PLACES
    xy = np.c_[g.lon[pts] * g.kx, g.lat[pts] * g.ky]
    gaps = np.hypot(*(xy[:, None] - xy[None]).transpose(2, 0, 1))[np.triu_indices(len(pts), 1)]
    assert gaps.min() >= max(place_loops.MIN_SPREAD_M, 12000.0 / place_loops.SPREAD_SHARE) - 1e-6


def test_a_start_where_no_polygon_has_the_length_gets_a_loop_through_places(monkeypatch):
    g, _ = grid(n=21)
    corner = (g.lon[0], g.lat[0])                           # every polygon from a corner runs off the grid
    monkeypatch.setattr(route_search, "PLACE_LOOPS", False)
    with pytest.raises(NoRouteError) as err:
        route_search.prepare_loop(g, corner, 6000.0)
    assert err.value.code == "no_loop"
    monkeypatch.setattr(route_search, "PLACE_LOOPS", True)
    prep = route_search.prepare_loop(g, corner, 6000.0)
    assert prep.base_nodes[0] == prep.base_nodes[-1] == 0 and abs(prep.base_length / 6000 - 1) <= loops.LOOP_TOLERANCE
    assert prep.base_shape[1] >= place_loops.MIN_ROUNDNESS and prep.rides and prep.zero
    X = np.random.default_rng(1).random((len(prep.cells), len(DIMENSION_NAMES)))
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = 1.0
    result = route_search.search(g, prep, X, w, add_alternatives=True)
    assert result.options
    for c in result.options.values():
        assert c.nodes[0] == c.nodes[-1] == 0 and abs(c.length_m / 6000 - 1) <= loops.LOOP_TOLERANCE


def test_a_start_where_no_loop_fits_at_all_still_has_no_loop():
    g, centre = grid(n=9)                                   # a 2.4 km square: no loop of 20 km
    with pytest.raises(NoRouteError) as err:
        route_search.prepare_loop(g, (g.lon[centre], g.lat[centre]), 20000.0)
    assert err.value.code == "no_loop"


def canopy_band(g, prep, x_from_m, x_to_m):
    """Scores with canopy only on the roads between x_from_m and x_to_m east of the start."""
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    X[:, CANOPY] = 0.0
    east = {}                                               # cell index -> metres east of the start
    for k in prep.allowed:
        x = ((g.lon[g.u[k]] + g.lon[g.v[k]]) / 2 - g.lon[prep.s]) * g.kx
        for i in g.flat[g.ptr[k]:g.ptr[k + 1]]:
            east[int(i)] = x
    for row, i in enumerate(prep.cells):
        if x_from_m <= east.get(int(i), -1e9) <= x_to_m:
            X[row, CANOPY] = 1.0
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = 1.0
    return X, w


@pytest.mark.parametrize("band", [(900, 1300), (-2000, -1500), (-1300, -900)])
def test_loops_through_places_fit_a_preference_for_a_few_far_roads_better(monkeypatch, band):
    """Canopy on a band of north-south roads only: the polygons pass it by, a loop through a place on it rides along it."""
    g, centre = grid()
    prep = route_search.prepare_loop(g, (g.lon[centre], g.lat[centre]), 8000.0)
    X, w = canopy_band(g, prep, *band)
    best = {}
    for on in (False, True):
        monkeypatch.setattr(route_search, "PLACE_LOOPS", on)
        result = route_search.search(g, prep, X, w, add_alternatives=True)
        assert result.options
        for c in result.options.values():
            assert c.nodes[0] == c.nodes[-1] == centre and abs(c.length_m / 8000 - 1) <= loops.LOOP_TOLERANCE
            assert (c.close or 0.0) <= 2.5 * loops.MAX_CLOSE
        best[on] = max(c.match for c in result.options.values())
    assert best[True] >= best[False] + 0.25
