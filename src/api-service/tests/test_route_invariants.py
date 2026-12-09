"""The rules every route search keeps (regression/invariants.py), checked on the regression cases of the Boston test
region with every preference. A new search algorithm must pass these unchanged; see docs/routing/search-interface.md."""
import numpy as np
import pytest

from api import route_search
from api.road_graph import NoRouteError
from api.route_search import Candidate, SearchResult
from regression.cases import PREFERENCES, build, load_cases
from regression.invariants import violations
from test_route_search import FAN_D, FAN_S, fan_graph

CASES = load_cases("city_ma_boston_big")
ROUTED = [c for c in CASES if c.expect_status is None]


def run(case, preference):
    built = build(case, preference)
    result = route_search.search(built.graph, built.prep, built.X, built.weights, built.must_have, built.reference,
                                 add_alternatives=True)
    return built, result


@pytest.mark.parametrize("preference", sorted(PREFERENCES))
@pytest.mark.parametrize("case", ROUTED, ids=lambda c: c.name)
def test_every_search_keeps_the_rules(case, preference):
    built, result = run(case, preference)
    assert violations(built.graph, built.prep, result) == []


@pytest.mark.parametrize("case", [c for c in ROUTED if "over_limit_before_fix" in c.tags], ids=lambda c: c.name)
def test_routes_once_over_the_limit_are_replaced_by_routes_inside_it(case):
    built, result = run(case, case.preference)
    assert result.options and violations(built.graph, built.prep, result) == []


def test_without_a_preference_only_the_shortest_route_is_offered():
    built = build(ROUTED[0])
    result = route_search.search(built.graph, built.prep, built.X, np.zeros_like(built.weights), [], built.reference,
                                 add_alternatives=True)
    assert result.options == {} and result.recommended == "shortest"
    assert violations(built.graph, built.prep, result) == []


@pytest.mark.parametrize("case", [c for c in CASES if c.expect_status], ids=lambda c: c.name)
def test_points_off_the_road_graph_get_no_route(case):
    with pytest.raises(NoRouteError) as error:
        build(case)
    assert error.value.code == (case.expect_code or error.value.code)


def test_the_rules_catch_a_route_over_the_limit_and_a_copy():
    # The fan: five separate routes 8, 10, 12, 14 and 16 long; with +50 % the limit is 12 (see test_route_search.py)
    graph = fan_graph()
    prep = route_search.prepare(graph, FAN_S, FAN_D, 0.5)

    def route(k, match=0.5):
        nodes, edges = [0, 2 + k, 1], [2 * k, 2 * k + 1]
        return Candidate(nodes, edges, float(graph.length[edges].sum()), match)

    shortest = route(0)
    result = SearchResult(shortest, {"efficient": route(1), "balanced": route(1, 0.6), "preferred": route(4, 0.9)}, "preferred",
                          1.0, np.zeros(len(prep.cells)))
    found = violations(graph, prep, result)
    assert any(v.startswith("preferred:") and "over the detour limit" in v for v in found)
    assert any(v.startswith("preferred:") and "outside the detour ellipse" in v for v in found)
    assert "efficient and balanced are the same route" in found
