"""tiles.join: states built one by one from their own map files make the same network as one file of the whole country."""
import h3
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest
from shapely.geometry import LineString

import tiles
from attributes import Restriction
from build_graph import build_graph

BORDER = -71.0
SIDE = 12                                                   # a grid of 12 x 12 junctions, about 160 m apart
ID = lambda i, j: 6_000_000_000 + 1000 * i + j              # OSM's node numbers do not fit in 32 bits
AT = {ID(i, j): (BORDER + (i - SIDE / 2) * 0.002, 42.0 + j * 0.0015) for i in range(SIDE) for j in range(SIDE)}
AT |= {ID(90, j): (BORDER - 0.014 - 0.002 * j, 41.99) for j in range(3)}      # a western road that only the east connects
AT |= {ID(91, j): (BORDER + 0.03, 42.0 + j * 0.0015) for j in range(3)}       # an eastern road that nothing connects
AT |= {ID(92, 0): (BORDER + 0.06, 42.02)}                                     # the end of a long road far in the east


def country():
    """The ways of the whole country as {way: its nodes}: rows and columns of the grid, and the odd ones."""
    row = lambda j, west, east: [ID(i, j) for i in range(west, east + 1)]                   # junction 6 is on the border
    ways = {100 + 20 * k + j: row(j, *part) for j in range(SIDE) for k, part in enumerate([(0, 6), (6, 8), (8, SIDE - 1)])}
    ways |= {200 + i: [ID(i, j) for j in range(SIDE)] for i in range(SIDE)}
    ways[300] = [ID(90, 0), ID(90, 1), ID(90, 2)]
    ways[301] = [ID(90, 2), ID(11, 0)]                                                      # starts in the west, ends in the east
    ways[302] = [ID(91, 0), ID(91, 1), ID(91, 2)]
    ways[303] = [ID(5, 5), ID(6, 5), ID(5, 5)]                                              # out and back over the border
    ways[304] = [ID(92, 0), ID(11, 11)]
    return ways


def map_file(ways, inside=lambda lon: True):
    """What pyrosm reads from a map file that holds every way with a node inside, whole, as Geofabrik cuts them."""
    ways = {way: at for way, at in ways.items() if any(inside(AT[n][0]) for n in at)}
    tags = {ID(6, 3): '{"barrier": "gate", "access": "private"}', ID(5, 8): '{"highway": "traffic_signals"}'}
    used = sorted({n for at in ways.values() for n in at})
    nodes = pd.DataFrame([dict(id=n, lon=AT[n][0], lat=AT[n][1], tags=tags.get(n)) for n in used])
    kind = lambda way: "cycleway" if way == 211 else "residential"                          # only the east has a bike path
    edges = pd.DataFrame([dict(u=a, v=b, id=way, highway=kind(way), bicycle=None, maxspeed="25 mph" if way < 200 else None,
                               geometry=LineString([AT[a], AT[b]])) for way, at in ways.items() for a, b in zip(at, at[1:])])
    return nodes, edges


RULES = [Restriction(105, ID(6, 5), 206, "no"), Restriction(105, ID(2, 5), 202, "only"), Restriction(145, ID(9, 5), 209, "no"),
         Restriction(302, ID(91, 1), 302, "no")]


def store(out, state, inside):
    nodes, edges = map_file(country(), inside)
    here = set(nodes.id)
    rules = [rule for rule in RULES if rule.via in here]
    out_nodes, out_edges, info = build_graph(nodes, edges, restrictions=rules, whole=True)
    return tiles.write_state(out, state, out_nodes, out_edges, info["restrictions"], source=f"{state}.osm.pbf", res=7)


def read(out, name):
    return pd.concat([pq.read_table(f).to_pandas() for f in sorted(out.glob(f"graph/*/{name}.parquet"))], ignore_index=True)


@pytest.fixture
def network(tmp_path, monkeypatch):
    monkeypatch.setattr(tiles, "BLOCK_EDGES", 40)                                          # several files per state
    west = store(tmp_path, "west", lambda lon: lon <= BORDER)
    east = store(tmp_path, "east", lambda lon: lon >= BORDER)
    assert west["graph"]["edges"] + east["graph"]["edges"] > len(map_file(country())[1])   # both hold the roads across the border
    assert len(west["blocks"]) > 1 and {t for b in west["blocks"] for t in b} & {t for b in east["blocks"] for t in b}
    return tmp_path, tiles.join(tmp_path, "two", ["west", "east"], regions=["state_w"], name="Two states")


def test_the_joined_network_is_the_network_of_the_whole_country(network):
    out, info = network
    nodes, edges, whole = build_graph(*map_file(country()), restrictions=RULES, whole=True)
    main = nodes.island.value_counts().idxmax()
    nodes, edges = nodes[nodes.island == main], edges[edges.island == main]
    got = read(out, "edges")
    road = lambda e: sorted(zip(e.way_id, e.u, e.v, e.length_m.round(6), e.cells.map(tuple), e.coords.map(tuple), e.maxspeed_mph.fillna(-1)))
    assert road(got) == road(edges)                         # every road once: none lost at the border, none double
    assert got.edge.is_unique and {300, 301} <= set(got.way_id) and 302 not in set(got.way_id)
    own = read(out, "nodes").drop_duplicates("node")
    assert sorted(zip(own.node, own.lon, own.lat, own.signal)) == sorted(zip(nodes.node, nodes.lon, nodes.lat, nodes.signal))
    assert info["graph"] == {"nodes": len(nodes), "edges": len(edges), "km": round(edges.length_m.sum() / 1000, 1)}
    assert "ref_lat" not in info and info["source"] == ["east.osm.pbf", "west.osm.pbf"]     # the states in order of name


def test_a_joined_tile_has_the_columns_of_any_other_and_the_far_ends_of_its_roads(network):
    out, info = network
    for tile, counts in info["tiles"].items():
        nodes, edges = (pq.read_table(out / "graph" / tile / f"{name}.parquet") for name in ("nodes", "edges"))
        assert (nodes.num_rows, edges.num_rows) == (counts["nodes"], counts["edges"])
        assert nodes.column_names == ["node", "lon", "lat", "signal"] and edges.column_names[:3] == ["edge", "u", "v"]
        assert not {"tile", "island", "far"} & set(edges.column_names)
        at = nodes.to_pandas().set_index("node")
        assert at.index.is_unique and {*edges["u"].to_pylist(), *edges["v"].to_pylist()} <= set(at.index)
        assert all(h3.latlng_to_cell(at.lat[u], at.lon[u], 7) == tile for u in edges["u"].to_pylist())
    assert sorted(p.name for p in (out / "graph").iterdir()) == sorted(info["tiles"])


def test_turn_rules_come_once_with_the_tile_of_their_junction(network):
    rules = pq.read_table(network[0] / "restrictions.parquet").to_pandas()
    assert sorted(zip(rules.from_way, rules.via, rules.to_way, rules.kind)) == sorted((r.from_way, r.via, r.to_way, r.kind) for r in RULES[:3])
    assert rules.tile.tolist() == [h3.latlng_to_cell(AT[v][1], AT[v][0], 7) for v in rules.via]


def test_a_closed_gate_on_the_border_is_cut_the_same_way_in_both_files(network):
    nodes = read(network[0], "nodes").drop_duplicates("node")
    gate = nodes[(nodes.lon == AT[ID(6, 3)][0]) & np.isclose(nodes.lat, AT[ID(6, 3)][1])]
    assert len(gate) == 4 and (gate.node < 0).all()           # one end for each of the four roads that meet there, none joined


def test_joining_again_with_fewer_states_removes_the_tiles_that_are_gone(network):
    out, info = network
    alone = tiles.join(out, "one", ["west"])
    assert set(alone["tiles"]) < set(info["tiles"])
    assert sorted(p.name for p in (out / "graph").iterdir()) == sorted(alone["tiles"])
    assert 300 not in set(read(out, "edges").way_id)          # without the east it is an island again
