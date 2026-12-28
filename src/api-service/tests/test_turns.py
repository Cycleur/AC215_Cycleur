"""Turn restrictions: how they are read from streets (road_graph.turn_rules) and what they do to a planned ride."""
import numpy as np
import pytest

from api import road_graph, route_search
from tests.graphs import streets

# A crossing 1 with a street to the west 0, east 2, north 3 and south 4, and a longer way round by the north-west: 3 - 5 - 0
#   edge 0: 0-1 west, 1: 1-2 east, 2: 1-3 north, 3: 1-4 south, 4: 3-5, 5: 5-0
CROSSING = [(0, 1), (1, 2), (1, 3), (1, 4), (3, 5), (5, 0)]
AT = [(0, 0), (200, 0), (400, 0), (200, 200), (200, -200), (0, 400)]


def crossing(*restrictions, **attributes):
    return streets(CROSSING, restrictions, at=AT, **attributes)


def route(g, s, t):
    found = road_graph.shortest_path(g, g.length, s, t)
    return None if found is None else found[0]


def test_a_turn_that_is_not_allowed_is_gone_round():
    assert route(crossing(), 0, 3) == [0, 1, 3]
    g = crossing((0, 1, 2, "no"))                                   # from the west to the north
    assert route(g, 0, 3) == [0, 5, 3] and route(g, 3, 0) == [3, 1, 0]      # the way back is still allowed
    assert route(g, 2, 3) == [2, 1, 3]                              # and so is the turn from another street


def test_a_ride_does_not_pass_the_junction_and_turn_round_to_get_past_the_rule():
    # Without 3-5-0 the only ways to the north are the turn itself, or riding on to the east or south and turning round there
    g = streets(CROSSING[:4], [(0, 1, 2, "no")], at=AT[:5])
    assert route(g, 0, 3) is None


def test_only_one_way_on_closes_the_other_streets_but_not_a_bike_path():
    g = crossing((0, 1, 1, "only"))                                 # from the west only straight on
    assert route(g, 0, 2) == [0, 1, 2] and route(g, 0, 3) == [0, 5, 3] and route(g, 0, 4) == [0, 5, 3, 1, 4]
    assert route(g, 2, 4) == [2, 1, 4]
    g = crossing((0, 1, 1, "only"), bike=[None, None, "path", None, None, None])
    assert route(g, 0, 3) == [0, 1, 3] and route(g, 0, 4) == [0, 5, 3, 1, 4]
    g = crossing((0, 1, 1, "only"), (0, 1, 3, "only"))              # two such rules: either of them
    assert route(g, 0, 2) == [0, 1, 2] and route(g, 0, 4) == [0, 1, 4] and route(g, 0, 3) == [0, 5, 3]


def test_a_rule_from_a_street_into_itself_does_not_close_the_street():
    ways = [7, 7, 8, 9, 10, 11]                                     # west and east are one street through the crossing
    g = crossing((7, 1, 7, "no"), ways=ways)                        # no U-turn
    assert route(g, 0, 2) == [0, 1, 2] and road_graph.turn_rules(g) is None
    g = crossing((7, 1, 8, "no"), ways=ways)                        # no turn to the north, from either side
    assert route(g, 0, 3) == [0, 5, 3] and route(g, 2, 3) == [2, 1, 0, 5, 3]


def test_a_rule_whose_streets_are_not_there_does_nothing():
    for rule in ((0, 1, 99, "no"), (99, 1, 2, "no"), (99, 1, 2, "only"), (0, 5, 2, "no"), (0, 1, 2, "no", [99]), (0, 1, 2, "only", [99])):
        assert route(crossing(rule), 0, 3) == [0, 1, 3], rule


def test_a_street_that_only_leads_into_a_road_closed_to_bikes_leads_nowhere():
    g = crossing((0, 1, 99, "only"))                                # street 99 is not in the graph
    assert route(g, 0, 2) == [0, 5, 3, 1, 2] and route(g, 2, 0) == [2, 1, 0]


# A divided street: east on 0-1-2, back west on 5-4-3, joined by short roads 1-4 and 2-5
#   edge 0: 0-1, 1: 1-2, 2: 5-4, 3: 4-3, 4: 1-4, 5: 2-5
DIVIDED = [(0, 1), (1, 2), (5, 4), (4, 3), (1, 4), (2, 5)]
SIDES = dict(ways=[1, 1, 2, 2, 3, 4], oneway=[1, 1, 1, 1, 0, 0], at=[(0, 0), (100, 0), (300, 0), (0, 20), (100, 20), (300, 20)],
             lengths=[100, 200, 200, 100, 20, 20])


def test_a_u_turn_over_a_short_road_between_the_two_sides():
    assert route(streets(DIVIDED, **SIDES), 0, 3) == [0, 1, 4, 3]
    g = streets(DIVIDED, [(1, 4, 2, "no", [3])], **SIDES)
    assert route(g, 0, 3) == [0, 1, 2, 5, 4, 3]                     # on to the next one
    assert route(g, 1, 3) == [1, 4, 3]                              # a ride that starts on the short road may take it
    assert g.conditions([0, 1, 4, 3], [0, 4, 3])["restricted_turns"] == 1
    assert g.conditions([0, 1, 2, 5, 4, 3], [0, 1, 5, 2, 3])["restricted_turns"] == 0


def test_a_rule_over_two_short_roads_and_one_inside_another():
    # 0-1-2-3-4 in a row, a side road at every node and a long way round from 0 to 4
    g = streets([(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 4)], [(0, 3, 3, "no", [1, 2])], lengths=[10, 10, 10, 10, 100, 100])
    assert route(g, 0, 4) == [0, 5, 4] and route(g, 1, 4) == [1, 2, 3, 4] and route(g, 0, 3) == [0, 1, 2, 3]
    g = streets([(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 4)], [(0, 3, 3, "no", [1, 2]), (1, 3, 3, "no", [2])], lengths=[10, 10, 10, 10, 100, 100])
    assert route(g, 1, 4) == [1, 0, 5, 4] and route(g, 2, 4) == [2, 3, 4]


def test_the_rules_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(road_graph, "OBEY_TURNS", False)
    assert route(crossing((0, 1, 2, "no")), 0, 3) == [0, 1, 3]


# A planned ride

def lonlat(g, node):
    return float(g.lon[node]), float(g.lat[node])


def test_the_shortest_route_of_a_ride_keeps_to_the_rules():
    g = crossing((0, 1, 2, "no"))
    prep = route_search.prepare(g, lonlat(g, 0), lonlat(g, 3))
    assert prep.base_nodes == [0, 5, 3] and prep.base_length == pytest.approx(g.length[4] + g.length[5])
    assert g.conditions(prep.base_nodes, prep.base_edges)["restricted_turns"] == 0
    through = route_search.prepare_through(g, [lonlat(g, 0), lonlat(g, 3), lonlat(g, 0)])
    assert through.base_nodes[:3] == [0, 5, 3]


def test_a_rider_may_walk_the_bike_through_a_junction_close_to_the_end():
    at = [*AT[:3], (200, 20), *AT[4:]]                              # the end is 20 m round the corner
    g = streets(CROSSING, [(0, 1, 2, "no")], at=at)
    prep = route_search.prepare(g, lonlat(g, 0), lonlat(g, 3))
    assert prep.base_nodes == [0, 1, 3] and prep.graph is not g
    assert prep.graph.conditions(prep.base_nodes, prep.base_edges)["restricted_turns"] == 1       # still told
    assert route(g, 0, 3) == [0, 5, 3]                                                            # other rides keep to the rule
    assert road_graph.walking(g, 5, 4) is g                                                       # no rule near these two


def test_rules_that_leave_no_way_at_all_are_ignored():
    g = streets(CROSSING[:4], [(0, 1, 2, "no")], at=AT[:5])
    prep = route_search.prepare(g, lonlat(g, 0), lonlat(g, 3))
    assert prep.base_nodes == [0, 1, 3] and prep.graph.conditions(prep.base_nodes, prep.base_edges)["restricted_turns"] == 1
    through = route_search.prepare_through(g, [lonlat(g, 0), lonlat(g, 3), lonlat(g, 4)])
    assert through.base_nodes == [0, 1, 3, 1, 4]


def test_far_away_ways_round_are_found_too():
    """The way round is looked for near the ride first, then farther and farther out."""
    n = 20                                                          # 200 m straight on, or 4.2 km round
    edges = [(0, 1), (1, 2), *((i, i + 1) for i in range(3, 3 + n - 1)), (0, 3), (3 + n - 1, 2)]
    g = streets(edges, [(0, 1, 1, "no")])
    prep = route_search.prepare(g, lonlat(g, 0), lonlat(g, 2))
    assert prep.base_length == pytest.approx(4200) and prep.base_nodes[1] == 3


def test_an_option_does_not_ride_out_and_back_on_the_same_road():
    assert route_search._ridden_twice([[0, 1, 2, 3]]) == 0
    assert route_search._ridden_twice([[0, 1, 2, 3, 1, 4]]) == 1
    assert route_search._ridden_twice([[0, 1], [1, 0]]) == 0        # another leg may come back the same way


@pytest.mark.parametrize("columns", [("from_way", "via", "to_way", "kind"), road_graph.RESTRICTION_COLUMNS])
def test_restrictions_are_read_from_files_with_and_without_the_streets_in_between(columns):
    table = dict(from_way=[0, 1], via=[1, 4], to_way=[2, 2], kind=["no", "no"], via_ways=[None, [3]])
    g = crossing()
    edges = dict(u=g.u, v=g.v, length_m=g.length, cells=[["c"]] * g.m, coords=[list(c) for c in g.coords],
                 way_id=np.arange(g.m), maxspeed_mph=[None] * g.m, lit=[None] * g.m, surface=[None] * g.m, bike=[None] * g.m, oneway=[0] * g.m)
    read = road_graph.from_tables(dict(lon=g.lon, lat=g.lat), edges, {c: table[c] for c in columns})
    assert route(read, 0, 3) == [0, 5, 3]
    assert route(road_graph.from_tables(dict(lon=g.lon, lat=g.lat), edges, None), 0, 3) == [0, 1, 3]
