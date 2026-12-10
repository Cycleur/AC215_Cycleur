"""Routes through stretches of road that fit the preference (api/attractors.py), and their place in route_search.search."""
import h3
import numpy as np
import pytest

from api import attractors, road_graph, route_search
from api.road_graph import Graph
from api.schemas import DIMENSION_NAMES
from tests.test_route_search import _random_graph

CANOPY = DIMENSION_NAMES.index("tree_canopy")

# S -- D is the direct road (1000 m). The way through P and Q is 1600 m (+60 %) and has 1200 m of ordinary road against the
# direct road's 1000: no sensitivity makes it the cheapest route, yet 400 m of it (P - Q) has tree canopy.
#   edge 0 S-D 1000 (plain), 1 S-P 600 (plain), 2 P-Q 400 (canopy), 3 Q-D 600 (plain)
POSITIONS = {0: (0, 0), 1: (1000, 0), 2: (300, 500), 3: (700, 500)}       # metres east and north of S
EDGES = [(0, 1, 1000), (0, 2, 600), (2, 3, 400), (3, 1, 600)]
KX, KY = road_graph.metres_per_degree(42.35)


def lonlat(node):
    x, y = POSITIONS[node]
    return -71.10 + x / KX, 42.35 + y / KY


CELLS = [h3.latlng_to_cell(*(np.mean([lonlat(a)[::-1], lonlat(b)[::-1]], axis=0)), 10) for a, b, _ in EDGES]


def graph() -> Graph:
    u, v, length = (np.array([e[i] for e in EDGES]) for i in range(3))
    lon, lat = (np.array([lonlat(i)[k] for i in range(4)]) for k in (0, 1))
    return Graph(lon, lat, u, v, length.astype(float), [[c] for c in CELLS], [[*lonlat(a), *lonlat(b)] for a, b, _ in EDGES])


def scores(g, prep):
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    for row, i in enumerate(prep.cells):
        X[row, CANOPY] = 1.0 if g.cell_list[i] == CELLS[2] else 0.0
    return X


def wants_canopy():
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = 1.0
    return w


@pytest.fixture
def setup():
    g = graph()
    prep = route_search.prepare(g, lonlat(0), lonlat(1), max_detour=0.75)
    return g, prep, scores(g, prep)


def edge_mismatch(g, prep, X):
    return route_search._measure(g, prep, X, wants_canopy(), [], None)[2]


def test_the_good_edges_are_the_best_ones_of_the_allowed_area(setup):
    g, prep, X = setup
    em = edge_mismatch(g, prep, X)
    assert list(attractors.good_edges(em, prep.allowed)) == [2]
    assert len(attractors.good_edges(np.full(g.m, 0.9), prep.allowed)) == 0       # nothing fits: no attractor
    assert len(attractors.good_edges(np.full(g.m, 0.5), prep.allowed)) == 0       # not even edges nothing is known about


def test_good_edges_that_touch_make_one_stretch_and_a_short_one_is_dropped(setup):
    g, prep, _ = setup
    found = attractors.stretches(g, np.array([1, 2]))                   # S-P and P-Q share P
    assert [(round(length), sorted(nodes)) for length, nodes in found] == [(1000, [0, 2, 3])]
    assert [length for length, _ in attractors.stretches(g, np.array([0, 2]))] == [1000.0, 400.0]
    assert attractors.stretches(g, np.array([], dtype=int)) == []
    lengths = np.array([1000, 600, attractors.MIN_STRETCH_M - 1, 600.0])
    short = Graph(g.lon, g.lat, g.u, g.v, lengths, [[c] for c in CELLS], [[*lonlat(a), *lonlat(b)] for a, b, _ in EDGES])
    assert attractors.stretches(short, np.array([2])) == []


def test_a_route_that_comes_back_to_a_node_loses_the_way_round():
    assert attractors._simple([0, 1, 2, 1, 3], [10, 11, 12, 13]) == ([0, 1, 3], [10, 13])
    assert attractors._simple([0, 1, 2, 3], [10, 11, 12]) == ([0, 1, 2, 3], [10, 11, 12])
    assert attractors._simple([0, 1, 2, 1, 0, 4], [10, 11, 12, 13, 14]) == ([0, 4], [14])


def test_a_route_goes_through_the_stretch_that_fits(setup):
    g, prep, X = setup
    em = edge_mismatch(g, prep, X)
    found = attractors.routes(g, prep.s, prep.t, prep.allowed, em, (1 + prep.max_detour) * prep.base_length)
    assert found and all(edges == [1, 2, 3] for _, edges, _ in found)
    assert all(nodes[0] == prep.s and nodes[-1] == prep.t for nodes, _, _ in found)


def test_no_route_is_longer_than_the_limit(setup):
    g, prep, X = setup
    em = edge_mismatch(g, prep, X)
    assert attractors.routes(g, prep.s, prep.t, prep.allowed, em, 1500.0) == []


def test_the_search_offers_the_ride_the_sweep_cannot_find(setup, monkeypatch):
    g, prep, X = setup
    monkeypatch.setattr(route_search, "USE_ATTRACTORS", False)
    without = route_search.search(g, prep, X, wants_canopy(), reference=None)
    assert without.options == {}                       # the ride through the canopy has more plain road than the direct one
    monkeypatch.setattr(route_search, "USE_ATTRACTORS", True)
    result = route_search.search(g, prep, X, wants_canopy(), reference=None)
    (best,) = result.options.values()                  # the one ride that fits better than the direct road
    assert best.edges == [1, 2, 3]
    assert best.match > result.shortest.match + 0.1
    assert best.length_m <= (1 + prep.max_detour) * prep.base_length
    assert result.improved


def test_a_preference_nothing_fits_changes_nothing(setup):
    g, prep, _ = setup
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    X[:, CANOPY] = 0.0
    result = route_search.search(g, prep, X, wants_canopy(), reference=None)
    assert result.options == {} and not result.improved


# ---------- road_graph.Through: the rides through every node from two searches ----------

def _check_ride(g, edges, allowed, nodes):
    """The edges join the nodes one after the other, are allowed, and none is ridden against a one-way street."""
    direction = road_graph.one_way(g)
    assert len(edges) == len(nodes) - 1 and set(edges) <= set(allowed.tolist())
    for e, p, q in zip(edges, nodes[:-1], nodes[1:]):
        assert {int(g.u[e]), int(g.v[e])} == {p, q}
        if direction is not None and direction[e]:
            assert (int(g.u[e]), int(g.v[e])) == ((p, q) if direction[e] == 1 else (q, p))


@pytest.mark.parametrize("one_way", [0.0, 0.3])
def test_a_ride_through_a_node_is_the_two_cheapest_legs(one_way):
    rng = np.random.default_rng(3)
    for _ in range(15):
        g = _random_graph(rng, one_way=one_way)
        allowed = np.flatnonzero(rng.random(g.m) < 0.9)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        cost = g.length * rng.uniform(1, 5, g.m)
        through = road_graph.Through(g, cost, s, t, allowed)
        for via in (s, t, *(int(x) for x in rng.integers(g.n, size=8))):
            first = road_graph.shortest_path(g, cost, s, via, allowed)
            second = road_graph.shortest_path(g, cost, via, t, allowed)
            if first is None or second is None:
                assert through.path(via) is None
                continue
            nodes, edges = through.path(via)
            assert (nodes, edges) == ([*first[0], *second[0][1:]], [*first[1], *second[1]])
            _check_ride(g, edges, allowed, nodes)


def test_a_ride_through_a_node_may_walk_the_bike_near_the_ends():
    """On a walking() graph the one-way streets near the start and the end go both ways."""
    rng = np.random.default_rng(4)
    for _ in range(15):
        g = _random_graph(rng, one_way=0.6)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        ride = road_graph.walking(g, s, t, radius=250.0)
        allowed = np.arange(g.m)
        cost = g.length * rng.uniform(1, 5, g.m)
        through = road_graph.Through(ride, cost, s, t, allowed)
        for via in (int(x) for x in rng.integers(g.n, size=8)):
            legs = [road_graph.shortest_path(ride, cost, s, via, allowed), road_graph.shortest_path(ride, cost, via, t, allowed)]
            if None in legs:
                assert through.path(via) is None
                continue
            nodes, edges = through.path(via)
            assert nodes == [*legs[0][0], *legs[1][0][1:]]
            _check_ride(ride, edges, allowed, nodes)
