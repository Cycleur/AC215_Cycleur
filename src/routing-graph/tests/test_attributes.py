import pandas as pd
from shapely.geometry import LineString

from attributes import bike_kind, edge_attributes, lit_flag, oneway_flag, restriction, speed_mph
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


def test_attributes_read_side_specific_lane_tags():
    row = dict(id=7, highway="secondary", maxspeed="25 mph", tags='{"cycleway:right": "lane"}')
    assert edge_attributes(row) == dict(way_id=7, maxspeed_mph=25.0, lit=None, surface=None, bike="lane", oneway=0)


def test_only_simple_restrictions_that_bind_bikes():
    members = [("way", "from", 1), ("node", "via", 2), ("way", "to", 3)]
    tags = {"type": "restriction", "restriction": "no_left_turn"}
    assert restriction(tags, members) == (1, 2, 3, "no")
    assert restriction({**tags, "restriction": "only_straight_on"}, members)[3] == "only"
    assert restriction({**tags, "except": "bicycle"}, members) is None
    assert restriction(tags, [("way", "from", 1), ("way", "via", 9), ("way", "to", 3)]) is None


def test_build_graph_records_lights_attributes_and_restrictions():
    nodes = pd.DataFrame([dict(id=10, lon=-71.10, lat=42.35, tags=None),
                          dict(id=11, lon=-71.09, lat=42.35, tags='{"highway": "traffic_signals"}'),
                          dict(id=12, lon=-71.09, lat=42.36, tags=None)])
    edges = pd.DataFrame([dict(u=10, v=11, id=100, highway="residential", lit="yes", geometry=LineString([(-71.10, 42.35), (-71.09, 42.35)])),
                          dict(u=11, v=12, id=200, highway="cycleway", lit=None, geometry=LineString([(-71.09, 42.35), (-71.09, 42.36)]))])
    out_nodes, out_edges, info = build_graph(nodes, edges, restrictions=[(100, 11, 200, "no"), (100, 99, 200, "no")])
    assert out_nodes.signal.tolist() == [False, True, False] and out_edges.way_id.tolist() == [100, 200]
    assert out_edges.lit.tolist()[0] == 1 and pd.isna(out_edges.lit.tolist()[1]) and out_edges.bike.tolist()[1] == "path"
    assert info["restrictions"].values.tolist() == [[100, 1, 200, "no"]]
