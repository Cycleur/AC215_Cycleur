"""Routes through "attractors": stretches of road that fit the preference, found before any route is searched.

route_search.search() finds, for each sensitivity s, the cheapest route under length x (1 + s x mismatch): it minimises the
metres that do NOT fit. A ride that first covers some ordinary roads to reach the few places that fit (a river, a park, a
historic street) has more such metres than the shortest route, whatever s is, so the search never offers it, however much of
it would fit. Here the places that fit are found first (the best-fitting roads of the allowed area, joined where they touch)
and a route is made through each of them: start -> attractor -> end.

It knows nothing about any one preference: an attractor is a road whose mismatch is among the lowest of the allowed
edges, for whatever the direction of the preference is (any of the dimensions, either sign, or a mix).
"""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from api import road_graph

GOOD_SHARE = 0.10        # a road is "good" when its mismatch is among the lowest GOOD_SHARE of the allowed roads ...
GOOD_MAX = 0.5           # ... and below this: a preference that nothing fits has no attractor (0.5 is a cell without a score)
MIN_STRETCH_M = 250.0    # a stretch of good road shorter than this is not worth a detour
VIA_PER_STRETCH = 4      # via points tried on one stretch: the one with the least detour, then others
SPREAD_M = 500.0         # two via points of one stretch are at least this far apart
MAX_VIA = 24             # via points tried in all, the stretches with the most good road first
LEG_SENSITIVITIES = (0.0, 16.0)   # each leg is the shortest, or the cheapest at this s (it rides good roads where that is cheap)


def good_edges(edge_mis: np.ndarray, allowed: np.ndarray) -> np.ndarray:
    """The allowed edges with the lowest mismatch."""
    values = edge_mis[allowed]
    if not len(values):
        return allowed
    threshold = min(GOOD_MAX, float(np.quantile(values, GOOD_SHARE)))
    return allowed[(values <= threshold) & (values < GOOD_MAX)]


def stretches(graph: road_graph.Graph, edges: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """The good edges joined where they share a node: [(length in metres, nodes)], the longest first, none shorter than MIN_STRETCH_M."""
    if not len(edges):
        return []
    u, v = graph.u[edges], graph.v[edges]
    nodes, inverse = np.unique(np.concatenate([u, v]), return_inverse=True)
    a, b = inverse[:len(u)], inverse[len(u):]
    _, label = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(len(nodes), len(nodes))), directed=False)
    length = np.bincount(label[a], weights=graph.length[edges], minlength=label.max() + 1)
    order = [c for c in np.argsort(-length) if length[c] >= MIN_STRETCH_M]
    return [(float(length[c]), nodes[label == c]) for c in order]


def _via_nodes(graph: road_graph.Graph, nodes: np.ndarray, detour: np.ndarray) -> list[int]:
    """Up to VIA_PER_STRETCH nodes of a stretch, the one with the least detour first, each at least SPREAD_M from the others."""
    xy = np.c_[graph.lon * graph.kx, graph.lat * graph.ky]
    chosen: list[int] = []
    for n in nodes[np.argsort(detour[nodes], kind="stable")]:
        if all(np.hypot(*(xy[n] - xy[m])) >= SPREAD_M for m in chosen):
            chosen.append(int(n))
            if len(chosen) == VIA_PER_STRETCH:
                break
    return chosen


def _simple(nodes: list[int], edges: list[int]) -> tuple[list[int], list[int]]:
    """The route without its loops: where it comes back to a node it has been at, the way round is cut out (the two legs may
    cross, or the second may start on the road the first arrived by)."""
    kept_nodes: list[int] = []
    kept_edges: list[int] = []
    place: dict[int, int] = {}
    for i, node in enumerate(nodes):
        if node in place:
            at = place[node]
            for dropped in kept_nodes[at + 1:]:
                del place[dropped]
            del kept_nodes[at + 1:]
            del kept_edges[at:]
        else:
            place[node] = len(kept_nodes)
            kept_nodes.append(node)
            if i:
                kept_edges.append(edges[i - 1])
    return kept_nodes, kept_edges


def routes(graph: road_graph.Graph, s: int, t: int, allowed: np.ndarray, edge_mis: np.ndarray, limit_m: float):
    """Routes from node s to node t through a stretch of good road, over the allowed edges and at most limit_m long:
    [(nodes, edges, sensitivity of the legs)]. Several may be the same route; the caller keeps each once."""
    ahead = road_graph.distances(graph, s)
    behind = road_graph.distances(graph, t, reverse=True)
    detour = ahead + behind                            # the shortest ride through each node
    vias: list[int] = []
    for _, nodes in stretches(graph, good_edges(edge_mis, allowed)):
        nodes = nodes[detour[nodes] <= limit_m]
        if len(nodes):
            vias += _via_nodes(graph, nodes, detour)
        if len(vias) >= MAX_VIA:
            break
    found = []
    for via in vias[:MAX_VIA]:
        if via in (s, t):
            continue
        for sensitivity in LEG_SENSITIVITIES:
            cost = graph.length * (1 + sensitivity * edge_mis) if sensitivity else graph.length
            first = road_graph.shortest_path(graph, cost, s, via, allowed)
            second = road_graph.shortest_path(graph, cost, via, t, allowed)
            if first is None or second is None:
                continue
            nodes, edges = _simple([*first[0], *second[0][1:]], [*first[1], *second[1]])
            if len(edges) and graph.length[edges].sum() <= limit_m:
                found.append((nodes, edges, sensitivity))
    return found
