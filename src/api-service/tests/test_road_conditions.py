"""What the road graph reports about a route: a tiny made-up graph, no files."""
import numpy as np

from api.road_graph import Graph


def graph(oneway=(0, 0, 0), restrictions=(), signal=(False, False, False, False), lengths=(100.0, 100.0, 100.0), **columns):
    attributes = dict(way_id=[1, 2, 3], maxspeed_mph=[25.0, 30.0, None], lit=[1, 0, None], surface=["asphalt", "gravel", None],
                      bike=["path", "lane", None], oneway=list(oneway))
    attributes.update(columns)
    return Graph(np.array([-71.1, -71.099, -71.098, -71.097]), np.array([42.35] * 4), np.array([0, 1, 2]), np.array([1, 2, 3]),
                 np.array(lengths), [["a"]] * 3, [[-71.1, 42.35, -71.099, 42.35]] * 3, attributes=attributes,
                 signal=np.array(signal), restrictions=tuple(restrictions))


def test_shares_of_the_length_and_unknown_is_not_no():
    c = graph(lengths=(100.0, 100.0, 200.0)).conditions([0, 1, 2, 3], [0, 1, 2])
    assert c["speed_limit_mapped"] == 0.5 and c["speed_limit_max_mph"] == 30 and c["over_25mph"] == 0.25
    assert c["lit"] == 0.25 and c["unlit"] == 0.25 and c["unpaved"] == 0.25 and c["surface_mapped"] == 0.5
    assert c["bike_path"] == 0.25 and c["bike_lane"] == 0.25 and c["shared_lane"] == 0


def test_one_way_depends_on_the_direction_of_travel():
    g = graph(oneway=(1, -1, 0))
    assert g.conditions([0, 1, 2, 3], [0, 1, 2])["against_one_way_m"] == 100       # the second street, ridden forwards
    assert g.conditions([3, 2, 1, 0], [2, 1, 0])["against_one_way_m"] == 100       # the first street, ridden backwards


def test_lights_at_one_junction_count_once():
    assert graph(signal=(True, False, False, True)).conditions([0, 1, 2, 3], [0, 1, 2])["traffic_lights"] == 2
    close = graph(signal=(False, True, True, False), lengths=(100.0, 20.0, 100.0))
    assert close.conditions([0, 1, 2, 3], [0, 1, 2])["traffic_lights"] == 1


def test_forbidden_and_only_turns():
    """How the restrictions are read is in test_turns.py."""
    path = ([0, 1, 2, 3], [0, 1, 2])
    assert graph(restrictions=[(1, 1, 2, "no")]).conditions(*path)["restricted_turns"] == 1
    assert graph(restrictions=[(1, 1, 2, "no"), (2, 2, 3, "no")]).conditions(*path)["restricted_turns"] == 2
    assert graph(restrictions=[(1, 1, 2, "only"), (2, 1, 1, "no")]).conditions(*path)["restricted_turns"] == 0
    assert graph(restrictions=[(1, 1, 1, "no")]).conditions(*path)["restricted_turns"] == 0       # a U-turn rule


def test_an_old_graph_without_attributes_reports_nothing():
    g = graph()
    g.attributes = None
    assert g.conditions([0, 1], [0]) is None
