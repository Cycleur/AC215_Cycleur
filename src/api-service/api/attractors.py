"""Routes through "attractors": stretches of road that fit the preference, found before any route is searched.
The sensitivity search minimises the metres that do not fit, so it never offers a ride that covers ordinary roads to reach
a river or a park. Here those stretches are found first, and a route is made through each: start, stretch, end.
"""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from api import road_graph

GOOD_SHARE = 0.10        # a road is good if its mismatch is in the lowest 10 % of the allowed roads
GOOD_MAX = 0.5           # and below this, so a preference nothing fits has no attractor; 0.5 is an unscored cell
MIN_STRETCH_M = 250.0    # a stretch of good road shorter than this is not worth a detour
VIA_PER_STRETCH = 4      # via points tried on one stretch: the one with the least detour, then others
SPREAD_M = 500.0         # two via points of one stretch are at least this far apart
MAX_VIA = 24             # via points tried in all, the stretches with the most good road first
LEG_SENSITIVITIES = (0.0, 16.0)   # a leg is the shortest, or the cheapest at s = 16; 0.0 must be included


def good_edges(edge_mis: np.ndarray, allowed: np.ndarray) -> np.ndarray:
    """The allowed edges with the lowest mismatch."""
    values = edge_mis[allowed]
    if not len(values):
        return allowed
    threshold = min(GOOD_MAX, float(np.quantile(values, GOOD_SHARE)))
    return allowed[(values <= threshold) & (values < GOOD_MAX)]


def stretches(graph: road_graph.Graph, edges: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """Good edges joined where they share a node, as [(length in metres, nodes)], longest first, none under MIN_STRETCH_M."""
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
    """Cut the loops out of a route wherever it returns to a node, as when two legs cross or the second starts back
    along the road the first arrived by."""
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


def routes(graph: road_graph.Graph, s: int, t: int, allowed: np.ndarray, edge_mis: np.ndarray, limit_m: float,
           max_via: int = MAX_VIA):
    """Routes from node s to node t through a stretch of good road, over the allowed edges and at most limit_m long.
    Returns [(nodes, edges, leg sensitivity)] through at most max_via via nodes; the caller drops duplicates."""
    good = stretches(graph, good_edges(edge_mis, allowed))
    if not good:
        return []
    # One pair of shortest-path trees per sensitivity gives the ride through every via node
    rides = {sensitivity: road_graph.Through(graph, graph.length * (1 + sensitivity * edge_mis), s, t, allowed)
             for sensitivity in LEG_SENSITIVITIES}
    shortest = rides[0.0]
    detour = shortest.from_s + shortest.to_t           # the shortest ride through each node
    vias: list[int] = []
    for _, nodes in good:
        nodes = nodes[detour[nodes] <= limit_m]
        if len(nodes):
            vias += _via_nodes(graph, nodes, detour)
        if len(vias) >= max_via:
            break
    found = []
    for via in vias[:max_via]:
        if via in (s, t):
            continue
        for sensitivity, ride in rides.items():
            path = ride.path(via)
            if path is None:
                continue
            nodes, edges = _simple(*path)
            if len(edges) and graph.length[edges].sum() <= limit_m:
                found.append((nodes, edges, sensitivity))
    return found


def leg_nodes(nodes, legs) -> list[list[int]]:
    """Split a ride's nodes into legs, given the edges of each leg. Neighbouring legs share their anchor node."""
    parts, at = [], 0
    for leg in legs:
        parts.append(list(nodes[at:at + len(leg) + 1]))
        at += len(leg)
    return parts


def near_ride(graph: road_graph.Graph, anchors, ride_nodes, legs, allowed: np.ndarray, edge_mis: np.ndarray, limit_m: float,
              costs: dict, factors=None, max_via: int = MAX_VIA):
    """Variants of a ride with one leg rerouted through a good stretch the ride does not take yet, each at most limit_m long.
    Returns [(nodes, edges, key, legs)]; the caller drops duplicates.

    The new leg is the cheapest way through a via node under costs[key], times factors[i] when given, and the other legs
    stay. Unlike routes(), the stretches nearest the ride come first: a change is wanted where the ride already is, and
    stretches farther away are mostly beyond a small change's length. At most max_via via nodes are tried per leg."""
    on = np.zeros(graph.m, bool)
    for leg in legs:
        on[np.asarray(leg, dtype=np.int64)] = True
    good = good_edges(edge_mis, allowed)
    good = stretches(graph, good[~on[good]])
    if not good:
        return []
    visited = np.zeros(graph.n, bool)
    visited[np.asarray(ride_nodes, dtype=np.int64)] = True
    lengths = [float(graph.length[leg].sum()) if len(leg) else 0.0 for leg in legs]
    total = sum(lengths)
    parts = leg_nodes(ride_nodes, legs)
    found = []
    for i, (a, b) in enumerate(zip(anchors[:-1], anchors[1:])):
        budget = limit_m - (total - lengths[i])
        if a == b or budget <= lengths[i]:
            continue
        reach = road_graph.Through(graph, graph.length, int(a), int(b), allowed)
        near = reach.from_s + reach.to_t <= budget                     # nodes on some way through this leg inside the limit
        edges = allowed[near[graph.u[allowed]] & near[graph.v[allowed]]]
        factor = 1.0 if factors is None else factors[i]
        rides = {key: road_graph.Through(graph, cost * factor, int(a), int(b), edges) for key, cost in costs.items()}
        first = next(iter(rides.values()))
        detour = first.from_s + first.to_t
        ranked = []                                                    # (cheapest ride through it, its via nodes to choose from)
        for _, nodes in good:
            nodes = nodes[near[nodes] & ~visited[nodes] & np.isfinite(detour[nodes])]
            if len(nodes):
                ranked.append((float(detour[nodes].min()), nodes))
        ranked.sort(key=lambda x: x[0])
        vias: list[int] = []
        for _, nodes in ranked:
            vias += _via_nodes(graph, nodes, detour)
            if len(vias) >= max_via:
                break
        for via in vias[:max_via]:
            for key, ride in rides.items():
                path = ride.path(via)
                if path is None:
                    continue
                nodes, edges_ = _simple(*path)
                if not edges_ or edges_ == list(legs[i]):
                    continue
                length = total - lengths[i] + float(graph.length[edges_].sum())
                if length <= limit_m:
                    new_legs = [list(leg) for leg in legs]
                    new_legs[i] = edges_
                    new_parts = parts[:i] + [nodes] + parts[i + 1:]
                    found.append(([int(anchors[0])] + [x for part in new_parts for x in part[1:]],
                                  [e for leg in new_legs for e in leg], key, new_legs))
    return found


def through_legs(graph: road_graph.Graph, anchors, rides: dict, allowed: np.ndarray, edge_mis: np.ndarray, limit_m: float,
                 max_via: int | None = None):
    """Variants of a ride through the anchors with one leg rerouted through a good stretch, each at most limit_m long.
    Returns [(nodes, edges, sensitivity, legs)].

    `rides` maps a sensitivity to the (nodes, legs) of the ride at that sensitivity, 0.0 being the base ride. The new leg
    comes from routes() at sensitivity s, and the other legs from rides[s], or from the base ride if there is none.
    max_via is shared among the legs by length; None allows MAX_VIA per leg."""
    base_nodes, base_legs = rides[0.0]
    lengths = [float(graph.length[leg].sum()) if len(leg) else 0.0 for leg in base_legs]
    total = sum(lengths)
    found = []
    for i, (a, b) in enumerate(zip(anchors[:-1], anchors[1:])):
        budget = limit_m - (total - lengths[i])
        if a == b or budget <= lengths[i]:
            continue
        share = MAX_VIA if max_via is None else max(1, int(max_via * lengths[i] / max(total, 1e-9)))
        for leg_nodes, leg_edges, sensitivity in routes(graph, int(a), int(b), allowed, edge_mis, budget, share):
            nodes, legs = rides.get(sensitivity, rides[0.0])
            parts, at = [], 0                     # nodes of each leg; legs meet at the anchors
            for leg in legs:
                parts.append(list(nodes[at:at + len(leg) + 1]))
                at += len(leg)
            legs = [list(leg) for leg in legs]
            parts[i], legs[i] = list(leg_nodes), list(leg_edges)
            edges = [e for leg in legs for e in leg]
            if edges and float(graph.length[edges].sum()) <= limit_m:
                found.append(([int(anchors[0])] + [x for part in parts for x in part[1:]], edges, sensitivity, legs))
    return found
