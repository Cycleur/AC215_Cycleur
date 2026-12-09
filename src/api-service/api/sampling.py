"""Score fewer cells: a coarse look first, the cells that decide the route afterwards ("sampling").

The Model Service scores a cell from its aerial tile, and that takes about half of a ride's time. A route only depends on the
cells under the roads it can take, and the score of a cell is close to that of its neighbours (the correlation is 0.74 between
cells next to each other, 0.16 eight cells away). So not every cell has to be scored:

  1. The cells are grouped in blocks: the 7 cells that share one H3 parent (one resolution coarser). One cell per block is scored.
  2. The cells that were not scored take the mean of the nearest scored cells (fill).
  3. A cheap look finds where routes would go on that field: the shortest route and the cheapest routes at a few sensitivities
     ("fast"), and also the routes through the stretches of road that fit the preference, as the search offers them ("careful").
  4. Every cell of the blocks those routes cross is scored (the blocks are "fine" where it matters), the rest is filled again.

Measured on the Boston test network (8 pairs x 8 preferences, search on the filled field, judged on the true scores):
  fast     scores 28 % of the cells; the best route fits 0.013 of match worse than with every cell scored (27 % of the rides
           lose more than 0.02, 14 % more than 0.05); the look takes 0.03 s
  careful  scores 64 % of the cells; no loss (-0.004: the extra routes found are as good); the look takes 0.7 s
Cells without an aerial tile are never sampled: they have no score either way. Only rides from one point to another are
sampled; rides through points and loops score every cell."""
import h3
import numpy as np

from api import attractors, road_graph, route_search

RING_MAX = 6                                  # a cell with no scored cell this many rings around it takes the mean of all scored cells
LOOK_SENSITIVITIES = (1.0, 8.0, 64.0, 512.0)  # the cheap look: the cheapest route at each of these (and the shortest route)


def first_pass(ids: list[str], usable: set[str]) -> list[str]:
    """One cell for each block of the usable cells: the block's centre cell, else its first usable cell (in the order of ids,
    which puts the cells nearest to the shortest route first)."""
    chosen: dict[str, str] = {}
    for cell in ids:
        if cell not in usable:
            continue
        block = h3.cell_to_parent(cell, h3.get_resolution(cell) - 1)
        if cell == h3.cell_to_center_child(block, h3.get_resolution(cell)):
            chosen[block] = cell
        else:
            chosen.setdefault(block, cell)
    return list(chosen.values())


def fill(ids: list[str], scores: dict[str, np.ndarray], usable: set[str]) -> dict[str, np.ndarray]:
    """Estimated scores for the usable cells that were not scored: the mean of the scored cells in the nearest ring around them
    (all scored cells where there is none within RING_MAX rings). A scored cell whose row is NaN (the model could not score it)
    is neither used nor estimated."""
    have = {c: v for c, v in scores.items() if not np.isnan(v).any()}
    if not have:
        return {}
    overall = np.mean(list(have.values()), axis=0)
    out = {}
    for cell in ids:
        if cell in scores or cell not in usable:
            continue
        for ring in range(1, RING_MAX + 1):
            near = [have[c] for c in h3.grid_ring(cell, ring) if c in have]
            if near:
                out[cell] = np.mean(near, axis=0)
                break
        else:
            out[cell] = overall
    return out


def look(graph: road_graph.Graph, prep: route_search.Prepared, edge_mis: np.ndarray, places: bool = False) -> np.ndarray:
    """The roads the routes of a cheap look use: the shortest route and the cheapest route at each of LOOK_SENSITIVITIES, and
    with `places` also the routes through the good stretches of road (attractors.py), as the search offers them."""
    edges = set(prep.base_edges)
    for sensitivity in LOOK_SENSITIVITIES:
        path = road_graph.shortest_path(graph, graph.length * (1 + sensitivity * edge_mis), prep.s, prep.t, prep.allowed)
        if path is not None:
            edges.update(path[1])
    if places:
        limit = (1 + prep.max_detour) * prep.base_length + 1e-6
        for _, route_edges, _ in attractors.routes(graph, prep.s, prep.t, prep.allowed, edge_mis, limit):
            edges.update(route_edges)
    return np.fromiter(edges, dtype=np.int64, count=len(edges))


def whole_blocks(ids: list[str], usable: set[str], graph: road_graph.Graph, edges: np.ndarray) -> list[str]:
    """Every usable cell of the blocks that the cells under these roads belong to."""
    under = graph.edge_cells(edges)
    blocks = {h3.cell_to_parent(graph.cell_list[i], h3.get_resolution(graph.cell_list[i]) - 1) for i in under}
    return [c for c in ids if c in usable and h3.cell_to_parent(c, h3.get_resolution(c) - 1) in blocks]


def sampled(prep: route_search.Prepared) -> bool:
    """Whether a ride can be sampled: a ride from one point to another (not through points, not a loop)."""
    return not prep.anchors and not prep.rides
