"""The land along a route for the advisor (api/scenery.py), on the toy graph of test_route_search."""
import numpy as np
import pytest

from api import route_search, scenery
from api.schemas import DIMENSION_NAMES
from tests.test_route_search import CANOPY, NODES, toy_graph, toy_scores

# S-B-C-D: 200 m of S-B without canopy, then B-C (500 m) and C-D (300 m) under trees
LENGTHS = [600, 200, 100, 500, 500, 300]
ROUTE = [1, 4, 5]
# the yardstick: every dimension spread evenly from 0 to 1, so its 2nd and 98th percentiles are 0.02 and 0.98
REFERENCE = np.repeat(np.linspace(0, 1, 101)[:, None], len(DIMENSION_NAMES), axis=1)


@pytest.fixture
def toy():
    graph = toy_graph(LENGTHS)
    prep = route_search.prepare(graph, NODES[0], NODES[4])
    return graph, prep, toy_scores(graph, prep)


def test_says_how_much_of_each_dimension_and_where_it_is_high(toy):
    graph, prep, X = toy
    land = scenery.along(graph, prep.cells, X, ROUTE, REFERENCE)
    assert set(land) == set(DIMENSION_NAMES)
    trees = land["tree_canopy"]
    assert trees["level"] == pytest.approx(0.8) and trees["high_share"] == pytest.approx(0.8)   # 800 of 1000 m
    assert trees["stretches"] == [[200, 1000]]
    middling = land["grassland"]                       # 0.5 everywhere: middling, and nowhere high
    assert middling["level"] == pytest.approx(0.5) and middling["high_share"] == 0 and middling["stretches"] == []


def test_a_route_with_too_little_scored_says_nothing(toy):
    graph, prep, X = toy
    X[:] = np.nan
    assert scenery.along(graph, prep.cells, X, ROUTE, REFERENCE) == {}
    assert scenery.along(graph, prep.cells, X, [], REFERENCE) == {}


def test_close_stretches_are_joined_short_ones_dropped_and_the_longest_kept_in_route_order():
    def stretches(high, lengths):
        end = np.cumsum(lengths, dtype=float)
        return scenery._stretches(np.array(high), end - lengths, end)

    # 300 m high, a 50 m gap, 300 m high: one stretch; 100 m high far after it: too short to name
    assert stretches([True, False, True, False, True], np.array([300, 50, 300, 500, 100])) == [[0, 650]]
    # four stretches: the three longest, from the start of the route
    lengths = np.array([300, 500, 900, 500, 250, 500, 400])
    assert stretches([True, False, True, False, True, False, True], lengths) == [[0, 300], [800, 1700], [2950, 3350]]


def test_the_scale_is_the_yardstick_not_the_route(toy):
    graph, prep, X = toy
    X[:, CANOPY] *= 0.5                                # the same route, half the canopy everywhere
    trees = scenery.along(graph, prep.cells, X, ROUTE, REFERENCE)["tree_canopy"]
    assert trees["level"] == pytest.approx(0.8 * (0.5 - 0.02) / 0.96, abs=1e-3) and trees["high_share"] == 0
