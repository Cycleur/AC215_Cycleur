"""Rules every route search must keep, whatever the algorithm. violations() lists the broken ones (empty: all kept).

They are checked on every regression case (tests/test_route_invariants.py, python -m regression.run) and are part of the
search contract (docs/routing/search-interface.md): a new algorithm may find other routes, but never break these.
"""
import numpy as np

from api import attractors, road_graph, route_search
from api.road_graph import Graph
from api.route_search import Candidate, Prepared, SearchResult


def _path_errors(graph: Graph, prep: Prepared, route: Candidate) -> list[str]:
    """A route must be one connected path from the start to the end that keeps to the turn restrictions. It may come back to
    a node only where a turn that is not allowed makes it go round."""
    nodes, edges = list(route.nodes), list(route.edges)
    if not nodes or nodes[0] != prep.s or nodes[-1] != prep.t:
        return ["does not run from the start to the end"]
    if len(edges) != len(nodes) - 1:
        return [f"has {len(nodes)} nodes but {len(edges)} edges"]
    errors = []
    if any({int(graph.u[k]), int(graph.v[k])} != {a, b} for k, a, b in zip(edges, nodes, nodes[1:])):
        errors.append("an edge does not join the two nodes it is listed between")
    if not road_graph.turns_allowed(graph, nodes, edges):
        errors.append("makes a turn that is not allowed")
    elif attractors.simple(graph, nodes, edges) != (nodes, edges):
        errors.append("visits a node twice without need (a loop)")
    length = float(graph.length[edges].sum()) if edges else 0.0
    if abs(length - route.length_m) > 0.5:
        errors.append(f"says it is {route.length_m:.0f} m long but its edges add up to {length:.0f} m")
    if not 0 <= route.match <= 1:
        errors.append(f"match {route.match} is outside 0..1")
    return errors


def violations(graph: Graph, prep: Prepared, result: SearchResult) -> list[str]:
    """Every rule the result breaks, as readable sentences."""
    out = []
    shortest = result.shortest
    if list(shortest.edges) != list(prep.base_edges):
        out.append("shortest: is not the shortest route found by prepare()")
    routes = {"shortest": shortest, **result.options}
    for name, route in routes.items():
        out += [f"{name}: {e}" for e in _path_errors(graph, prep, route)]

    limit = (1 + prep.max_detour) * prep.base_length + 1e-6
    allowed = set(np.asarray(prep.allowed).tolist())
    for name, route in result.options.items():
        if name not in route_search.OPTION_NAMES:
            out.append(f"{name}: is not one of the option names {route_search.OPTION_NAMES}")
        if route.length_m > limit:
            out.append(f"{name}: {route.length_m / prep.base_length - 1:+.1%} is over the detour limit of {prep.max_detour:+.1%}")
        if route.length_m < prep.base_length - 1e-6:
            out.append(f"{name}: is shorter than the shortest route")
        if not set(route.edges) <= allowed:
            out.append(f"{name}: uses roads outside the detour ellipse (their cells were never scored)")
    if len(result.options) > route_search.WANTED_OPTIONS:
        out.append(f"offers {len(result.options)} options, at most {route_search.WANTED_OPTIONS}")

    names = list(routes)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if set(routes[a].edges) == set(routes[b].edges):
                out.append(f"{a} and {b} are the same route")
            elif (overlap := route_search._overlap(graph, routes[a], routes[b])) >= route_search.RELAXED_OVERLAP:
                out.append(f"{a} and {b} run along each other for {overlap:.0%} (at most {route_search.RELAXED_OVERLAP:.0%})")

    better = sorted(((n, c) for n, c in result.options.items() if c.match > shortest.match + route_search.MIN_GAIN),
                    key=lambda nc: nc[1].length_m)
    for (a, ca), (b, cb) in zip(better, better[1:]):
        if not (cb.length_m > ca.length_m and cb.match > ca.match):
            out.append(f"{b}: is longer than {a} but does not fit the preference better")

    if result.recommended not in ("shortest", *result.options):
        out.append(f"recommends {result.recommended!r}, which is not offered")
    elif result.recommended != "shortest":
        worth = route_search._worth_it(shortest, list(result.options.values()), prep.base_length)
        if not any(result.options[result.recommended] is c for c in worth):
            out.append(f"recommends {result.recommended}, which is not worth its extra length")
    if "preferred" in result.options and len(result.options) > 1:
        best = max(c.match for c in result.options.values())
        if result.options["preferred"].match < best - 1e-9:
            out.append("preferred: is not the option that fits the preference best")
    mismatch = np.asarray(result.mismatch, dtype=float)
    if len(mismatch) != len(prep.cells):
        out.append(f"mismatch has {len(mismatch)} values for {len(prep.cells)} cells")
    elif np.any((mismatch[~np.isnan(mismatch)] < 0) | (mismatch[~np.isnan(mismatch)] > 1)):
        out.append("a cell's mismatch is outside 0..1")
    return out
