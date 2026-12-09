"""api/sampling.py: one cell per H3 block first, the blocks the routes cross next, the rest estimated from the neighbours."""
import h3
import numpy as np

from api import route_search, sampling
from api.schemas import DIMENSION_NAMES
from tests import test_route
from tests.test_route import BODY, REGION, client
from tests.test_route_search import FAN_CELLS, FAN_D, FAN_S, fan_graph

D = len(DIMENSION_NAMES)
ORIGIN = h3.latlng_to_cell(42.36, -71.06, 10)
CELLS = sorted(h3.grid_disk(ORIGIN, 4))                         # a patch of 61 cells: about 9 blocks
BLOCK = h3.cell_to_parent(ORIGIN, 9)


toy = test_route.toy                       # the fixture that fakes the model and the graph


def vector(x):
    return np.full(D, float(x))


def test_first_pass_takes_one_cell_per_block_and_prefers_the_centre():
    chosen = sampling.first_pass(CELLS, set(CELLS))
    blocks = [h3.cell_to_parent(c, 9) for c in chosen]
    assert len(blocks) == len(set(blocks)) == len({h3.cell_to_parent(c, 9) for c in CELLS})
    assert ORIGIN in chosen or h3.cell_to_center_child(BLOCK, 10) in chosen
    assert h3.cell_to_center_child(BLOCK, 10) in chosen         # the centre cell of a block that has it
    assert len(chosen) < len(CELLS) / 3


def test_first_pass_skips_cells_without_imagery_and_keeps_a_block_without_a_centre():
    centre = h3.cell_to_center_child(BLOCK, 10)
    usable = set(CELLS) - {centre}
    chosen = sampling.first_pass(CELLS, usable)
    assert centre not in chosen
    assert any(h3.cell_to_parent(c, 9) == BLOCK for c in chosen)       # another cell of the block stands in
    assert set(chosen) <= usable


def test_fill_uses_the_nearest_ring_and_leaves_scored_and_unusable_cells_alone():
    scores = {ORIGIN: vector(1.0)}
    far = next(iter(h3.grid_ring(ORIGIN, 3)))
    usable = set(CELLS) - {far}
    estimates = sampling.fill(CELLS, scores, usable)
    assert ORIGIN not in estimates and far not in estimates
    assert set(estimates) == usable - {ORIGIN}
    assert all(np.allclose(v, 1.0) for v in estimates.values())       # one scored cell: everyone takes its value
    scores[next(iter(h3.grid_ring(ORIGIN, 3)))] = vector(0.0)
    second = sampling.fill(CELLS, scores, usable)
    neighbour = next(iter(h3.grid_ring(ORIGIN, 1)))
    assert np.allclose(second[neighbour], 1.0)                        # the nearest scored cell decides, not the mean of all


def test_fill_ignores_cells_the_model_could_not_score():
    scores = {ORIGIN: vector(0.8), next(iter(h3.grid_ring(ORIGIN, 1))): np.full(D, np.nan)}
    estimates = sampling.fill(CELLS, scores, set(CELLS))
    assert all(np.allclose(v, 0.8) for v in estimates.values())
    assert sampling.fill(CELLS, {ORIGIN: np.full(D, np.nan)}, set(CELLS)) == {}


def test_look_finds_the_shortest_route_and_the_cheapest_ones():
    graph = fan_graph()
    prep = route_search.prepare(graph, FAN_S, FAN_D, 1.0)
    mismatch = np.zeros(len(graph.length))                       # edge 2k, 2k+1 belong to route k: the longest routes fit best
    for k in range(5):
        mismatch[2 * k:2 * k + 2] = 1.0 - k / 4
    edges = set(sampling.look(graph, prep, mismatch).tolist())
    assert {0, 1} <= edges                                        # the shortest route (8 long)
    assert {8, 9} <= edges                                        # the cheapest route at a high sensitivity (16 long)


def test_whole_blocks_lists_every_usable_cell_of_the_blocks_under_the_edges():
    graph = fan_graph()
    sibling = next(c for c in h3.cell_to_children(h3.cell_to_parent(FAN_CELLS[0], 9), 10) if c != FAN_CELLS[0])
    ids = [*FAN_CELLS, sibling]
    assert sibling in sampling.whole_blocks(ids, set(ids), graph, np.array([0]))
    assert sibling not in sampling.whole_blocks(ids, set(ids) - {sibling}, graph, np.array([0]))
    assert FAN_CELLS[2] not in sampling.whole_blocks(ids, set(ids), graph, np.array([0]))      # another route's block


def test_a_ride_between_two_points_is_sampled_and_a_loop_or_a_ride_through_points_is_not():
    graph = fan_graph()
    plain = route_search.prepare(graph, FAN_S, FAN_D, 1.0)
    assert sampling.sampled(plain)
    plain.anchors = [(0.0, 0.0)]
    assert not sampling.sampled(plain)


# ---------- the ride itself ----------

def route_search_limit(monkeypatch):
    """The fan's longest route is twice the shortest: allow it, so that all ten cells are on the ride."""
    monkeypatch.setattr(route_search, "MAX_DETOUR", 1.0)


def live(**extra):
    return {**BODY, "score_source": "live", "region_id": REGION, **extra}


def scored(sent):
    return sorted(c for batch in sent for c in batch)


def test_sampling_off_scores_every_cell_of_the_ride(toy, monkeypatch):
    route_search_limit(monkeypatch)
    client.post("/route", json=live())
    assert scored(toy) == sorted(FAN_CELLS)


def test_sampling_on_gives_the_same_routes_when_every_block_has_one_cell(toy, monkeypatch):
    """The fan's cells are in blocks of their own, so the first pass scores them all: nothing is estimated."""
    route_search_limit(monkeypatch)
    plain = client.post("/route", json=live()).json()
    toy.clear()
    sampled = client.post("/route", json=live(sampling="fast")).json()
    assert [r["geometry"] for r in sampled["routes"]] == [r["geometry"] for r in plain["routes"]]
    assert scored(toy) == sorted(FAN_CELLS)


def test_sampling_on_scores_fewer_cells_and_still_returns_routes(toy, monkeypatch):
    route_search_limit(monkeypatch)
    only = FAN_CELLS[0]
    monkeypatch.setattr(sampling, "first_pass", lambda ids, usable: [only])
    data = client.post("/route", json=live(sampling="fast")).json()
    sent = set(scored(toy))
    assert only in sent and len(sent) < len(FAN_CELLS)           # the first pass sent one cell, the look added the routes' blocks
    assert [r["kind"] for r in data["routes"]][0] == "shortest" and len(data["routes"]) >= 1


def test_sampling_is_ignored_for_precomputed_scores(toy):
    client.post("/route", json={**BODY, "sampling": "fast", "region_id": REGION})
    assert all(c in FAN_CELLS for batch in toy for c in batch)


def test_careful_sampling_also_looks_at_the_routes_through_good_stretches(toy, monkeypatch):
    route_search_limit(monkeypatch)
    seen = []
    real = sampling.look
    monkeypatch.setattr(sampling, "look", lambda graph, prep, mis, places=False: seen.append(places) or real(graph, prep, mis, places))
    monkeypatch.setattr(sampling, "first_pass", lambda ids, usable: [FAN_CELLS[0]])
    assert client.post("/route", json=live(sampling="fast")).status_code == 200
    assert client.post("/route", json=live(sampling="careful")).status_code == 200
    assert seen == [False, True]


def test_sampling_takes_only_the_three_levels():
    assert client.post("/route", json=live(sampling="everything")).status_code == 422
