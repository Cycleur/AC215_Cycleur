"""Road networks in tiles (api/network.py), on tests/data/networks/boston: the Boston test region cut into H3 resolution-7
tiles by src/routing-graph/tiles.py (from-region --res 7). A ride planned on the tiles around it must be exactly the ride
planned on the region's whole graph (tests/graphs.py). The API routes every region on a network: there is no other way."""
import json
import time
from pathlib import Path

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from api import model_client, network, preference_parser, regions, road_graph, route_search, routing
from api.logging import request_context
from api.road_graph import NoRouteError
from api.schemas import DIMENSION_NAMES, AgentResult, DimensionWeight, Preference, TileScore
from api.service import app
from regression.cases import LIMITS, build, load_cases
from regression.invariants import violations
from tests.graphs import whole_boston

NETWORKS = Path(__file__).parent / "data" / "networks"
REGION = "city_ma_boston_big"
CASES = [c for c in load_cases(REGION) if c.expect_status is None]
client = TestClient(app)


@pytest.fixture
def tiles(monkeypatch):
    """Route the Boston test region on its network."""
    monkeypatch.setattr(network, "ROOT", str(NETWORKS))
    network.clear()
    yield network.of_region(REGION)
    network.clear()


def points(case):
    (o_lat, o_lon), (d_lat, d_lon) = case.origin, case.destination
    return (o_lon, o_lat), (d_lon, d_lat)


def edges_of(graph, edge_ids):
    """Network-wide edge numbers (on the whole region graph they are its own edge numbers)."""
    ids = getattr(graph, "edge_ids", None)
    return sorted(int(ids[k]) if ids is not None else int(k) for k in edge_ids)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_the_tiles_around_a_ride_give_the_same_prepare_as_the_whole_graph(case, tiles):
    start, end = points(case)
    whole = whole_boston()
    expected = route_search.prepare(whole, start, end, LIMITS["max_detour"], LIMITS["max_extra_m"])
    graph = tiles.area(start, end, LIMITS["max_detour"], LIMITS["max_extra_m"])
    prep = route_search.prepare(graph, start, end, LIMITS["max_detour"], LIMITS["max_extra_m"])
    assert graph.n < whole.n or len(graph.tiles) == len(tiles.tiles)
    assert prep.base_length == pytest.approx(expected.base_length)
    assert graph.route_coords(prep.base_nodes, prep.base_edges) == whole.route_coords(expected.base_nodes, expected.base_edges)
    assert edges_of(graph, prep.allowed) == edges_of(whole, expected.allowed)
    assert prep.cell_ids(graph) == expected.cell_ids(whole)
    assert prep.max_detour == expected.max_detour


def test_tiles_under_the_ellipse_are_added_after_the_first_guess(tiles):
    case = next(c for c in CASES if c.name == "harvard_south_end")
    start, end = points(case)
    first = tiles._ring(tiles._line(start, end)) & tiles.tiles
    graph = tiles.area(start, end, LIMITS["max_detour"], LIMITS["max_extra_m"])
    assert first < graph.tiles                     # +100 % reaches beyond one ring of resolution-7 tiles


def test_tiles_and_joined_graphs_are_read_once(tiles, monkeypatch):
    start, end = points(CASES[0])
    first = tiles.area(start, end)
    reads = []
    real = network._read
    monkeypatch.setattr(network, "_read", lambda *a: reads.append(a) or real(*a))
    assert tiles.area(start, end) is first and reads == []


def test_the_tiles_of_a_ride_are_read_at_the_same_time_and_logged(tiles, monkeypatch):
    real, running, most = network._read, [0], [0]

    def slow(*a):
        running[0] += 1
        most[0] = max(most[0], running[0])
        time.sleep(0.02)                               # a file from the bucket takes a while: the others start meanwhile
        running[0] -= 1
        return real(*a)

    monkeypatch.setattr(network, "_read", slow)
    fields = {}
    token = request_context.set(fields)
    try:
        graph = tiles.area(*points(CASES[0]))
    finally:
        request_context.reset(token)
    assert most[0] > 1
    assert fields["graph_tiles_read"] == len(graph.tiles) and fields["graph_read_ms"] > 0     # each tile once, logged


def test_nothing_is_read_at_start_up(tiles, monkeypatch):
    reads = []
    monkeypatch.setattr(network, "_read", lambda *a: reads.append(a))
    with TestClient(app):                              # starts the app as Cloud Run does
        pass
    assert reads == []


def test_tiles_without_cells_or_scores_are_not_looked_for(tiles, monkeypatch):
    cells = route_search.prepare(graph := tiles.area(*points(CASES[0])), *points(CASES[0])).cell_ids(graph)
    groups = tiles._by_tile(cells)
    assert set(groups) <= tiles.cell_tiles and set(groups) <= tiles.score_tiles[routing.regions.MODEL_RUN_ID]
    reads = []
    real = network._read
    monkeypatch.setattr(network, "_read", lambda *a: reads.append(a[1]) or real(*a))
    monkeypatch.setattr(tiles, "cell_tiles", frozenset())
    monkeypatch.setattr(tiles, "score_tiles", {})
    assert tiles.imagery(cells) == set() and tiles.precomputed(routing.regions.MODEL_RUN_ID, cells) == [] and reads == []
    network.clear()
    net = network.of_region(REGION)
    monkeypatch.setattr(net, "cell_tiles", None)       # a network.json without the lists: every tile is looked for
    monkeypatch.setattr(net, "score_tiles", None)
    assert net.imagery(cells) and net.precomputed(routing.regions.MODEL_RUN_ID, cells)
    assert sorted(r for r in reads if r.startswith(("cells/", "scores/"))) == sorted(
        [f"cells/{t}.parquet" for t in groups] + [f"scores/{routing.regions.MODEL_RUN_ID}/{t}.parquet" for t in groups])


def test_warming_a_point_reads_its_tiles_so_a_ride_there_does_not(tiles, monkeypatch):
    """Presentation mode (api/showcase.py): the roads, scores and cell lists of the tiles around the middle of the map."""
    start, end = points(CASES[0])
    warmed = tiles._ring({tiles.tile_of(*start)}, 2) & tiles.tiles
    assert tiles.warm(*start, 2, routing.regions.MODEL_RUN_ID) == len(warmed) > 1
    assert warmed <= set(tiles._tiles)
    reads = []
    real = network._read
    monkeypatch.setattr(network, "_read", lambda *a: reads.append(a[1]) or real(*a))
    graph = tiles.area(start, end)
    cells = route_search.prepare(graph, start, end).cell_ids(graph)
    assert tiles.imagery(cells) and tiles.precomputed(routing.regions.MODEL_RUN_ID, cells)
    read = {r.split("/")[-2] if r.startswith("graph/") else r.split("/")[-1].removesuffix(".parquet")
            for r in reads if r.startswith(("graph/", "cells/", "scores/"))}
    assert not read & warmed                            # only tiles farther out are read now


def test_a_ride_without_a_route_says_why(tiles):
    harbour, boston = (-71.0465, 42.3861), (-71.0655, 42.3550)
    with pytest.raises(NoRouteError) as far:
        tiles.area(harbour, boston)
    assert far.value.code == "too_far_from_road" and far.value.info["which"] == "start" and far.value.info["distance_m"] > 500
    with pytest.raises(NoRouteError) as outside:
        tiles.area(boston, (-70.0, 42.35))
    assert outside.value.code == "outside_coverage" and outside.value.info == {"which": "end"}


def test_a_ride_over_too_large_an_area_is_refused_before_its_tiles_are_read(tiles, monkeypatch):
    start, end = points(CASES[0])
    first = tiles._ring(tiles._line(start, end)) & tiles.tiles
    assert sum(tiles.tile_nodes[t] for t in first) > 0 and set(tiles.tile_nodes) == tiles.tiles     # network.json lists them
    monkeypatch.setattr(network, "MAX_RIDE_NODES", 1)
    reads = []
    monkeypatch.setattr(network, "_read", lambda *a: reads.append(a))
    with pytest.raises(NoRouteError) as big:
        tiles.area(start, end)
    assert big.value.code == "too_large" and big.value.info["nodes"] > big.value.info["max_nodes"] == 1
    assert reads == []                                 # nothing was read for it: a large ride cannot fill the memory


def test_the_app_is_told_in_a_sentence_that_a_ride_is_too_large(tiles, monkeypatch):
    monkeypatch.setattr(network, "MAX_RIDE_NODES", 1)
    routing.clear_prepared()
    answer = client.post("/route/plan", json=ride(CASES[0]))
    assert answer.status_code == 422
    assert answer.json()["code"] == "too_large" and answer.json()["detail"] == network.TOO_LARGE


def test_a_ride_within_the_limit_is_planned_as_before(tiles, monkeypatch):
    start, end = points(CASES[0])
    whole = tiles.area(start, end)
    network.clear()
    monkeypatch.setattr(network, "MAX_RIDE_NODES", sum(tiles.tile_nodes[t] for t in whole.tiles))   # exactly its size
    again = network.of_region(REGION).area(start, end)
    assert again.tiles == whole.tiles and again.n == whole.n


def _write_network(root: Path, nodes, edges):
    """A tiny network of resolution-7 tiles: nodes [(lon, lat)], edges [(u, v, length)]."""
    tiles = [h3.latlng_to_cell(lat, lon, 7) for lon, lat in nodes]
    info = {"network": "tiny", "tile_res": 7, "regions": ["tiny_region"], "tiles": {}}
    for tile in sorted(set(tiles)):
        own = [k for k, (u, _, _) in enumerate(edges) if tiles[u] == tile]
        ids = sorted({i for i, t in enumerate(tiles) if t == tile} | {edges[k][1] for k in own})
        folder = root / "tiny" / "graph" / tile
        folder.mkdir(parents=True)
        pq.write_table(pa.table({"node": ids, "lon": [nodes[i][0] for i in ids], "lat": [nodes[i][1] for i in ids],
                                 "signal": [False] * len(ids)}), folder / "nodes.parquet")
        pq.write_table(pa.table({"edge": own, "u": [edges[k][0] for k in own], "v": [edges[k][1] for k in own],
                                 "length_m": [float(edges[k][2]) for k in own],
                                 "cells": [[h3.latlng_to_cell(nodes[edges[k][0]][1], nodes[edges[k][0]][0], 10)] for k in own],
                                 "coords": [[*nodes[edges[k][0]], *nodes[edges[k][1]]] for k in own]},
                                schema=pa.schema([("edge", pa.int64()), ("u", pa.int64()), ("v", pa.int64()), ("length_m", pa.float64()),
                                                  ("cells", pa.list_(pa.string())), ("coords", pa.list_(pa.float64()))])),
                       folder / "edges.parquet")
        info["tiles"][tile] = {"nodes": len(ids), "edges": len(own)}
    (root / "tiny" / "network.json").write_text(json.dumps(info))


def test_two_roads_that_never_meet_are_not_connected(tmp_path, monkeypatch):
    nodes = [(-71.100, 42.350), (-71.098, 42.350), (-71.100, 42.354), (-71.098, 42.354)]
    _write_network(tmp_path, nodes, [(0, 1, 165), (2, 3, 165)])
    monkeypatch.setattr(network, "ROOT", str(tmp_path))
    network.clear()
    with pytest.raises(NoRouteError) as cut:
        network.of_region("tiny_region").area(nodes[0], nodes[3])
    assert cut.value.code == "not_connected"
    graph = network.of_region("tiny_region").area(nodes[0], nodes[1])
    assert graph.m == 2 and list(graph.edge_ids) == [0, 1]
    network.clear()


def test_a_region_no_network_lists_is_not_served(tmp_path, monkeypatch):
    monkeypatch.setattr(network, "ROOT", str(tmp_path))            # no network at all
    network.clear()
    assert network.of_region(REGION) is None and network.of_region("../etc") is None and network.served() == []
    with pytest.raises(road_graph.UnknownGraphError):
        routing.graph_for(REGION, *points(CASES[0]))
    assert client.post("/route/plan", json=ride(CASES[0])).status_code == 404
    assert client.get("/regions").json() == {"regions": []}
    network.clear()


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_every_search_on_tiles_keeps_the_rules(case, tiles):
    built = build(case)
    assert hasattr(built.graph, "tiles")
    result = route_search.search(built.graph, built.prep, built.X, built.weights, built.must_have, built.reference,
                                 add_alternatives=True)
    assert violations(built.graph, built.prep, result) == []


# ---------- through the API ----------

@pytest.fixture
def no_model(monkeypatch):
    """Gemini and the Model Service replaced: shade is wanted; the model knows no cell. Records the cells it was sent."""
    sent = []

    def predict(cells, on_batch=None):
        sent.extend(t.h3_index for t in cells)
        rows = [TileScore(h3_index=t.h3_index, scores=None, status="not_downloaded") for t in cells]
        if on_batch:
            on_batch(rows)
        return rows

    weights = [DimensionWeight(dimension="tree_canopy", reason="shade", weight=1.0)]
    monkeypatch.setattr(preference_parser, "get_preference",
                        lambda text: AgentResult(preference=Preference(weights=weights), attempts=[], used_fallback=False))
    monkeypatch.setattr(model_client, "predict", predict)
    return sent


def ride(case, **extra):
    start, end = points(case)
    return {"origin": {"lon": start[0], "lat": start[1]}, "destination": {"lon": end[0], "lat": end[1]}, "text": "shade",
            "region_id": REGION, **LIMITS, **extra}


@pytest.mark.parametrize("case", [c for c in CASES if c.name in ("harvard_south_end", "south_end_jamaica_pond")], ids=lambda c: c.name)
def test_the_api_plans_the_same_routes_on_tiles(case, no_model, monkeypatch):
    # both are measured against the model's yardstick: only the tiles differ
    whole = client.post("/route", json=ride(case)).json()
    monkeypatch.setattr(network, "ROOT", str(NETWORKS))
    network.clear()
    routing.clear_prepared()
    tiled = client.post("/route", json=ride(case)).json()
    network.clear()
    shape = lambda answer: [(r["kind"], r["geometry"]["coordinates"], r["match"]) for r in answer["routes"]]
    assert shape(tiled) == shape(whole) and tiled["recommended"] == whole["recommended"]
    assert (tiled["cells_scored"], tiled["cells_without_score"]) == (whole["cells_scored"], whole["cells_without_score"])


def test_the_route_log_line_says_what_was_read_and_how_much_was_scored(tiles, no_model, capsys):
    routing.clear_prepared()
    capsys.readouterr()
    assert client.post("/route", json=ride(CASES[0])).status_code == 200
    log = json.loads(capsys.readouterr().out.splitlines()[-1])     # what Cloud Logging gets, not just the request's fields
    assert log["event"] == "route_completed"
    assert log["graph_tiles_read"] > 0 and log["cell_tiles_read"] > 0 and log["score_tiles_read"] > 0
    assert all(log[f"{kind}_read_ms"] >= 0 for kind in ("graph", "cell", "score"))
    assert 0 < log["scored_share"] <= 1 and log["too_few_scores"] is False


def test_cells_without_an_aerial_tile_are_never_sent_to_the_model(tiles, no_model):
    case = next(c for c in CASES if c.name == "harvard_south_end")
    answer = client.post("/route", json=ride(case, score_source="live")).json()
    imagery = tiles.imagery(routing.prepare(routing.RouteRequest(**ride(case)))[1].cell_ids(tiles.area(*points(case), **LIMITS)))
    assert no_model and set(no_model) <= imagery                 # only cells with a tile went to the model
    assert answer["cells_without_score"] == answer["cells_scored"] # it knew none of them, and the rest were never asked


def test_scores_come_from_the_network_tiles(tiles):
    case = CASES[0]
    graph = tiles.area(*points(case))
    prep = route_search.prepare(graph, *points(case))
    cells = prep.cell_ids(graph)
    scores = tiles.precomputed(routing.regions.MODEL_RUN_ID, cells)
    row, X = regions.scores(REGION)                                   # the region's own scores file, which sync copied
    expected = {c: dict(zip(DIMENSION_NAMES, X[row[c]].tolist())) for c in cells if c in row}
    assert {s.h3_index: s.scores for s in scores} == expected
    assert tiles.precomputed("another-model", cells) == []
    assert set(DIMENSION_NAMES) == set(scores[0].scores) and np.isfinite(list(scores[0].scores.values())).all()


def test_joined_graphs_and_prepared_rides_are_kept_within_a_number_of_nodes(tiles, monkeypatch):
    rides = [points(c) for c in CASES[:3]]
    graphs = [tiles.area(*r) for r in rides]
    assert len(tiles._graphs) > 1
    monkeypatch.setattr(network, "MAX_NODES", graphs[-1].n)          # room for one graph only
    tiles._graphs.clear()
    for r in rides:
        tiles.area(*r)
    assert len(tiles._graphs) == 1 and next(iter(tiles._graphs.values())).n <= network.MAX_NODES

    monkeypatch.setattr(routing, "PREPARED_MAX_NODES", 1)              # smaller than any graph: only the newest ride stays
    for start, end in rides:
        routing.prepare(routing.RoutePlanRequest(origin={"lon": start[0], "lat": start[1]},
                                                 destination={"lon": end[0], "lat": end[1]}, region_id=REGION))
    assert len(routing._prepared) == 1
