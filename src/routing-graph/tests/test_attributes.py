import sys

import pandas as pd
from shapely.geometry import LineString

from attributes import EDGE_COLUMNS, Restriction, bike_kind, bus_only, closed_gate, edge_attributes, lit_flag, oneway_flag, speed_mph, turn_restrictions
from build_graph import build_graph


def test_speed_is_in_mph_and_missing_stays_missing():
    assert speed_mph("25 mph") == 25 and speed_mph("40") == 24.9 and speed_mph("20 mph;25 mph") == 20
    assert speed_mph(None) is None and speed_mph(float("nan")) is None and speed_mph("signals") is None


def test_lit_has_three_answers():
    assert (lit_flag("yes"), lit_flag("24/7"), lit_flag("no"), lit_flag(None)) == (1, 1, 0, None)


def test_kinds_of_bike_facility():
    assert bike_kind("cycleway", [], None) == "path" and bike_kind("path", [], "designated") == "path"
    assert bike_kind("primary", [None, "lane"], None) == "lane" and bike_kind("tertiary", ["shared_lane"], None) == "shared"
    assert bike_kind("residential", ["no", "separate"], None) is None and bike_kind("footway", [], "dismount") is None


def test_one_way_for_bikes():
    assert oneway_flag("yes", None, None, []) == 1 and oneway_flag("-1", None, None, []) == -1
    assert oneway_flag(None, "roundabout", None, []) == 1 and oneway_flag("no", None, None, []) == 0
    assert oneway_flag("yes", None, "no", []) == 0 and oneway_flag("yes", None, None, ["opposite_lane"]) == 0
    # one-way for bikes alone, and lanes that lead against the street
    assert oneway_flag("no", None, "yes", []) == 1 and oneway_flag("yes", None, "-1", []) == -1
    assert oneway_flag("yes", None, None, ["lane"], ["-1"]) == 0 and oneway_flag("yes", None, None, ["track"], [None, "no"]) == 0
    assert oneway_flag("yes", None, None, ["lane"], ["yes"]) == 1 and oneway_flag("no", None, None, ["lane"], ["yes"]) == 0


def test_attributes_read_side_specific_lane_tags():
    row = dict(id=7, highway="secondary", maxspeed="25 mph", tags='{"cycleway:right": "lane"}')
    assert edge_attributes(row) == dict(way_id=7, maxspeed_mph=25.0, lit=None, surface=None, bike="lane", oneway=0, walk=0)
    row = dict(id=8, highway="footway", bicycle="dismount", oneway="yes", tags='{"cycleway:left:oneway": "-1"}')
    assert edge_attributes(row)["walk"] == 1 and edge_attributes(row)["oneway"] == 0


def test_roads_for_buses_alone():
    assert bus_only("busway", None) and bus_only("busway", "no")
    assert not bus_only("busway", "yes") and not bus_only("residential", None)


def test_gates_a_rider_cannot_pass():
    for tags in ({"access": "private"}, {"access": "no"}, {"bicycle": "no", "foot": "yes"}, {"locked": "yes"}):
        assert closed_gate({"barrier": "gate", **tags}) and closed_gate({"barrier": "lift_gate", **tags})
    assert closed_gate({"barrier": "turnstile"})
    for tags in ({}, {"access": "yes"}, {"access": "private", "bicycle": "yes"}, {"locked": "yes", "bicycle": "permissive"},
                 {"bicycle": "dismount"}, {"motor_vehicle": "no"}):
        assert not closed_gate({"barrier": "gate", **tags})
    assert not closed_gate({"barrier": "bollard", "access": "no"}) and not closed_gate({"highway": "crossing"})


def test_restrictions_that_bind_bikes():
    members = [("way", "from", 1), ("node", "via", 2), ("way", "to", 3)]
    tags = {"type": "restriction", "restriction": "no_left_turn"}
    assert turn_restrictions(tags, members) == [(1, 2, 3, "no", (), None)]
    assert turn_restrictions({**tags, "restriction": "only_straight_on"}, members)[0].kind == "only"
    for other in ({"except": "bicycle"}, {"restriction": "no_right_turn_on_red"}, {"restriction": "only_u_turn"}, {"type": "route"}):
        assert turn_restrictions({**tags, **other}, members) == []
    assert turn_restrictions({"type": "restriction", "restriction:hgv": "no_left_turn"}, members) == []       # trucks alone
    assert turn_restrictions(tags, members[:2]) == [] and turn_restrictions(tags, members[::2]) == []         # a street or the junction missing


def test_restrictions_over_a_street_in_between_at_some_hours_and_from_several_streets():
    tags = {"type": "restriction", "restriction": "no_u_turn"}
    assert turn_restrictions(tags, [("way", "from", 1), ("way", "via", 9), ("way", "to", 3)]) == [(1, None, 3, "no", (9,), None)]
    members = [("way", "from", 1), ("node", "via", 2), ("way", "to", 3)]
    hours = {"type": "restriction", "restriction:conditional": "no_left_turn @ (Mo-Fr 07:00-09:00)"}
    assert turn_restrictions(hours, members) == [(1, 2, 3, "no", (), "Mo-Fr 07:00-09:00")]
    entry = {"type": "restriction", "restriction": "no_entry"}
    assert [r.from_way for r in turn_restrictions(entry, [("way", "from", 4), *members])] == [4, 1]


def test_build_graph_records_lights_attributes_and_restrictions():
    nodes = pd.DataFrame([dict(id=10, lon=-71.10, lat=42.35, tags=None),
                          dict(id=11, lon=-71.09, lat=42.35, tags='{"highway": "traffic_signals"}'),
                          dict(id=12, lon=-71.09, lat=42.36, tags=None)])
    edges = pd.DataFrame([dict(u=10, v=11, id=100, highway="residential", lit="yes", geometry=LineString([(-71.10, 42.35), (-71.09, 42.35)])),
                          dict(u=11, v=12, id=200, highway="cycleway", lit=None, geometry=LineString([(-71.09, 42.35), (-71.09, 42.36)]))])
    rules = [Restriction(100, 11, 200, "no"), Restriction(100, 99, 200, "no"), Restriction(100, 11, 300, "no")]
    out_nodes, out_edges, info = build_graph(nodes, edges, restrictions=rules)          # one junction and one street are not there
    assert out_nodes.signal.tolist() == [False, True, False] and out_edges.way_id.tolist() == [100, 200]
    assert out_edges.lit.tolist()[0] == 1 and pd.isna(out_edges.lit.tolist()[1]) and out_edges.bike.tolist()[1] == "path"
    assert info["restrictions"].values.tolist() == [[100, 1, 200, "no", [], None]]


def street_map(tags=None, main="residential", **last):
    """Four nodes in a row, 1-2-3-4, on streets 10, 20 and 30, and a street 40 from 1 straight to 4. `tags` are node 2's."""
    at = {1: (-71.10, 42.35), 2: (-71.099, 42.35), 3: (-71.098, 42.35), 4: (-71.097, 42.35)}
    nodes = pd.DataFrame([dict(id=i, lon=x, lat=y, tags=tags if i == 2 else None) for i, (x, y) in at.items()])
    rows = [dict(u=u, v=v, id=way, highway=main if way == 10 else "service", bicycle=None, geometry=LineString([at[u], at[v]]))
            for u, v, way in ((1, 2, 10), (2, 3, 20), (3, 4, 30), (1, 4, 40))]
    rows[-1].update(last)
    return nodes, pd.DataFrame(rows)


def test_a_closed_gate_cuts_the_road_and_both_sides_stay():
    shut = '{"barrier": "gate", "access": "private"}'
    out_nodes, out_edges, _ = build_graph(*street_map(shut))
    assert len(out_edges) == 4 and len(out_nodes) == 5                         # the gate's node is there twice, not joined
    ends = [int(out_edges[end][k]) for k, end in ((0, "v"), (1, "u"))]
    assert ends[0] != ends[1] and out_nodes.lon[ends[0]] == out_nodes.lon[ends[1]] == -71.099
    assert len(build_graph(*street_map(shut, main="trunk"))[0]) == 4           # a drawbridge's gate
    assert len(build_graph(*street_map('{"barrier": "gate"}'))[0]) == 4        # nothing says it is closed


def test_roads_for_buses_alone_are_left_out():
    assert build_graph(*street_map(highway="busway"))[1].way_id.tolist() == [10, 20, 30]
    assert build_graph(*street_map(highway="busway", bicycle="yes"))[1].way_id.tolist() == [10, 20, 30, 40]


def test_a_restriction_over_a_street_in_between_is_kept_at_its_last_junction():
    _, _, info = build_graph(*street_map(), restrictions=[Restriction(10, None, 30, "no", (20,), "Mo-Fr"), Restriction(10, None, 30, "no", (99,))])
    assert info["restrictions"].values.tolist() == [[10, 2, 30, "no", [20], "Mo-Fr"]]       # node 3, number 2


def test_an_only_rule_into_a_road_closed_to_bikes_is_kept():
    _, _, info = build_graph(*street_map(), restrictions=[Restriction(10, 2, 77, "only"), Restriction(10, 2, 77, "no"), Restriction(77, 2, 10, "only")])
    assert info["restrictions"].values.tolist() == [[10, 1, 77, "only", [], None]]


def test_edge_attributes_reads_only_the_columns_build_graph_keeps():
    class Row(dict):
        asked = set()

        def get(self, key, default=None):
            self.asked.add(key)
            return super().get(key, default)

    edge_attributes(Row(id=1, highway="residential", tags='{"cycleway:left": "lane"}'))
    assert Row.asked == set(EDGE_COLUMNS)


def test_a_large_network_built_by_several_processes_is_the_same(monkeypatch):
    streets = 90
    nodes = pd.DataFrame([dict(id=i, lon=-71.1 + i * 0.001, lat=42.35, tags=None) for i in range(streets + 1)])
    edges = pd.DataFrame([dict(u=i, v=i + 1, id=1000 + i, highway="residential", bicycle=None,
                               maxspeed="25 mph" if i >= 60 else None, lit="yes" if i < 30 else None,     # missing in some chunks
                               geometry=LineString([(-71.1 + i * 0.001, 42.35), (-71.1 + (i + 1) * 0.001, 42.35)]))
                          for i in range(streets)])
    alone = build_graph(nodes, edges)[1]
    monkeypatch.setattr(sys.modules["build_graph"], "CHUNK", 20)
    shared = build_graph(nodes, edges)[1]
    pd.testing.assert_frame_equal(alone, shared)
    assert shared.way_id.tolist() == list(range(1000, 1000 + streets))
