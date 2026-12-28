"""Score fewer cells ("sampling"): one cell per H3 block first, then every cell of the blocks the likely routes cross.
Scoring takes about half of a ride's time, and neighbouring cells score alike (correlation 0.74), so unscored cells are
filled from the nearest scored ones. Only rides from one point to another are sampled.

Measured on the Boston test network, 8 pairs x 8 preferences, against every cell scored:
  fast     scores 28 % of the cells, best route's match 0.013 worse, look takes 0.03 s
  careful  also routes through the good stretches, scores 64 % of the cells with no loss, look takes 0.7 s
"""
import h3
import numpy as np

from api import attractors, road_graph, route_search

RING_MAX = 6                                  # beyond this many rings, fall back to the mean of all scored cells
LOOK_SENSITIVITIES = (1.0, 8.0, 64.0, 512.0)  # sensitivities tried by the cheap look, besides the shortest route


def first_pass(ids: list[str], usable: set[str]) -> list[str]:
    """One usable cell per block: its centre cell if usable, else the first in `ids`, which lists cells near the shortest
    route first."""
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
    """Estimates for unscored usable cells, the mean of the scored cells in the nearest ring that has any.
    Cells the model returned NaN for are neither used nor estimated."""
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
    """Edges used by a cheap look: the shortest route and the cheapest route at each of LOOK_SENSITIVITIES.
    With `places`, also the routes through the good stretches of road (attractors.py)."""
    edges = set(prep.base_edges)
    network = road_graph.Network(graph, prep.allowed, keep=(prep.s, prep.t))
    for sensitivity in LOOK_SENSITIVITIES:
        path = network.path(graph.effort * (1 + sensitivity * edge_mis), prep.s, prep.t)
        if path is not None:
            edges.update(path[1])
    if places:
        limit = (1 + prep.max_detour) * prep.base_length + 1e-6
        for _, route_edges, _ in attractors.routes(graph, prep.s, prep.t, prep.allowed, edge_mis, limit, network=network):
            edges.update(route_edges)
    return np.fromiter(edges, dtype=np.int64, count=len(edges))


def whole_blocks(ids: list[str], usable: set[str], graph: road_graph.Graph, edges: np.ndarray) -> list[str]:
    """Every usable cell of the blocks that the cells under these roads belong to."""
    under = graph.edge_cells(edges)
    blocks = {h3.cell_to_parent(graph.cell_list[i], h3.get_resolution(graph.cell_list[i]) - 1) for i in under}
    return [c for c in ids if c in usable and h3.cell_to_parent(c, h3.get_resolution(c) - 1) in blocks]


def sampled(prep: route_search.Prepared) -> bool:
    """True for a ride from one point to another. Rides through points and loops score every cell."""
    return not prep.anchors and not prep.rides
