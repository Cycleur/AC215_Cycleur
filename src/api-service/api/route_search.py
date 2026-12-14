"""Preference-aware route search on the road graph.

Steps (see plan_route in routing.py for the orchestration):
  1. prepare(): snap, shortest route, detour ellipse and the H3 cells under it. Needs no preference and no scores,
     so the cells can be sent to the Model Service while Gemini parses the text.
  2. search(): predicted scores + preference -> per-cell mismatch -> per-edge cost -> routes.
     Cost of an edge = length x (1 + s x mismatch). Several sensitivities s give several candidate routes. Three of them
     are offered, spread over the allowed extra length (20 %, 50 % and 100 % of the maximum detour), clearly different
     from each other and from the shortest route (they run along each other for at most MAX_OVERLAP of their length) and in length (at least
     MIN_LENGTH_STEP apart), each longer one fitting the preference better than the shorter ones. When the preference
     does not yield three such routes, different routes are added with a penalty method; an added route that fits better
     than the shortest one must keep that order too (longer = fits better), so a request may get fewer than three options.
     Routes through the stretches of road that fit best are made apart (attractors.py); a ride through via points gets them
     one leg at a time, and the short options it would get without them stay candidates (see search()).

The preference weights are split into a direction (what to look for, scaled so the largest weight is 1) and an
intensity (the largest absolute weight). Mismatch uses the direction only. The intensity chooses which offered route is
recommended, among the ones worth their length (_worth_it: each step up in length buys MIN_GAIN_PER_DETOUR of match per
unit of detour); when none is, the shortest route is recommended.
"""
from dataclasses import dataclass, field
from typing import NamedTuple

import h3
import numpy as np
from scipy.spatial import cKDTree

from api import attractors, loops, place_loops, road_graph, score_math
from api.road_graph import Graph, NoRouteError

# Large values matter for sparse preferences (water, farmland): few places fit, so a detour only pays off at a high s.
# Steps of sqrt(2): a route is the cheapest one only inside a narrow range of s, and a coarser grid steps over it.
SENSITIVITIES = tuple(0.25 * 2 ** (k / 2) for k in range(25))      # 0.25 ... 1024
OPTION_NAMES = ("efficient", "balanced", "preferred")
WANTED_OPTIONS = len(OPTION_NAMES)      # every request should get this many options besides the shortest route
# The search area is fixed once the two points are known: routes at most this much longer than the shortest one. The extra
# length is also capped in metres, or a long trip would cover (and score) the whole area.
MAX_DETOUR = 0.5
MAX_EXTRA_M = 2000.0
TIER_FRACTIONS = (0.2, 0.5, 1.0)        # the three options are the best routes within these fractions of the maximum detour
MIN_GAIN = 0.005                        # a route improves on the shortest one only if its match is higher by this much
MIN_GAIN_PER_DETOUR = 0.1               # a route is recommended only if every step up in length buys this much match per unit of detour (+1 point per +10 %)
ALTERNATIVE_SENSITIVITY = 8             # the s used to look for different routes when the preference gives too few
MAX_OVERLAP = 0.7                       # two offered routes (or an option and the shortest route) may run along each other for at most this part of the shorter one
RELAXED_OVERLAP = 0.85                  # last resort, when the road network holds no three routes that differ by MAX_OVERLAP
NEAR_M = 60.0                           # streets closer than this count as the same street: parallel streets one block apart look alike on the map
NEAR_BOUND = float(np.nextafter(NEAR_M, np.inf))    # KD-tree queries stop beyond NEAR_M (only "within NEAR_M" matters)
MIN_LENGTH_STEP = 0.03                  # two options should differ in length by at least this fraction of the shortest route
PENALTIES = (1.1, 1.2, 1.35, 1.5, 2.0, 3.0, 5.0, 10.0)   # cost factor per route already using a road, tried from gentle to strong
MISSING_MISMATCH = 0.5      # cells without a prediction count as neither good nor bad
RIDE_SENSITIVITIES = SENSITIVITIES[::2]        # a ride through points tries every other s (the sweep's bisection needs one s -> t route)
LOOP_SENSITIVITIES = (1.0, 8.0, 64.0)          # a loop from a length: per heading, besides s = 0
USE_ATTRACTORS = True       # also offer routes through the stretches of road that fit the preference (api/attractors.py); False: the sweep alone
SHORT_OPTIONS_MIN_DETOUR = 0.25     # a ride through points that may grow by more than this share (prep.max_detour) keeps the options it
                                    # gets without attractors (sweep + fill-ins) next to the attractor routes; a longer ride (the
                                    # default 10 km cap leaves it <= 25 %: about 40 km and more) skips that step, it costs time
LONG_RIDE_MAX_VIA = 24              # such a long ride tries this many attractor via points in all, shared by its legs by length
                                    # (a shorter ride: attractors.MAX_VIA per leg)
PLACE_LOOPS = True          # a loop from a length also goes through the places that fit, tails cut (api/place_loops.py); False: polygons alone
MAX_SNAP_M = road_graph.COVERAGE_MARGIN_M   # a point farther than this from every road gets no route (too_far_from_road)


@dataclass
class Prepared:
    s: int
    t: int
    snap_m: tuple[float, float]
    base_nodes: list[int]
    base_edges: list[int]
    base_length: float
    allowed: np.ndarray      # edge ids inside the detour ellipse
    cells: np.ndarray        # indexes into graph.cell_list of the cells under those edges, nearest to the base route first
    max_detour: float = MAX_DETOUR   # the extra length the ellipse allows, as a fraction of the shortest route
    prepare_ms: float = 0.0  # time spent loading the graph and preparing, filled in by the caller for diagnostics
    graph: Graph | None = field(default=None, repr=False, compare=False)    # the graph this ride runs on (road_graph.walking)
    # Rides through points (loops.py); empty for a ride from s to t.
    anchors: tuple = ()      # the nodes the ride goes through, in order (the start first, the end last; a loop ends where it began)
    base_legs: tuple = ()    # the legs of the base route (edge lists)
    base_shape: tuple = (0.0, None)      # loops.shape of the base route
    # A loop from a length: one ride per heading, the Network over all of them and what is known at s = 0
    rides: tuple = ()
    loop_m: float | None = None
    network: object = field(default=None, repr=False, compare=False)
    pricer: object = field(default=None, repr=False, compare=False)
    zero: dict = field(default_factory=dict, repr=False, compare=False)    # anchors -> (path, legs, shape) at s = 0

    def cell_ids(self, graph: Graph) -> list[str]:
        return [graph.cell_list[i] for i in self.cells]


@dataclass
class Candidate:
    nodes: list[int]
    edges: list[int]
    length_m: float
    match: float             # 1 - length-weighted mean mismatch (1 = every metre fits the preference)
    sensitivity: float = 0.0  # the s that produced this route (0 for the shortest route)
    points: np.ndarray | None = field(default=None, repr=False, compare=False)   # the route as points 25 m apart, in metres (cached)
    tree: cKDTree | None = field(default=None, repr=False, compare=False)        # a KD-tree of those points (cached)
    overlaps: dict = field(default_factory=dict, repr=False, compare=False)      # id(other route) -> (other route, overlap)
    close: float | None = None       # rides through points: share of the length within loops.CLOSE_M of another leg
    roundness: float | None = None   # a ride that ends where it began: 4 pi A / P^2 (loops.shape)
    anchors: tuple = ()              # the points the route goes through (a loop from a length: one set per heading)


@dataclass
class SearchResult:
    shortest: Candidate
    options: dict[str, Candidate]     # option name -> route; three distinct routes when the graph allows it
    recommended: str                  # "shortest" or an option name
    intensity: float
    mismatch: np.ndarray = field(default_factory=lambda: np.empty(0))   # per cell of Prepared.cells
    candidates: list[Candidate] = field(default_factory=list)           # every distinct route found, shortest first
    improved: bool = False            # at least one option fits the preference better than the shortest route


def detour_limit(base_length: float, max_detour: float | None = None, max_extra_m: float | None = None) -> float:
    """The largest extra length, as a fraction of the shortest route: max_detour, but at most max_extra_m metres
    (defaults MAX_DETOUR and MAX_EXTRA_M; the rider can choose others in the app)."""
    fraction = MAX_DETOUR if max_detour is None else max_detour
    metres = MAX_EXTRA_M if max_extra_m is None else max_extra_m
    return min(fraction, metres / base_length) if base_length > 0 else fraction


def prepare(graph: Graph, start: tuple[float, float], end: tuple[float, float], max_detour: float | None = None,
            max_extra_m: float | None = None) -> Prepared:
    """start, end: (lon, lat). max_detour, max_extra_m: the two caps of detour_limit (the smaller one wins)."""
    s, s_m, t, t_m = road_graph.snap_points(graph, start, end)          # too_far_from_road beyond MAX_SNAP_M
    if s == t:
        raise _need_loop_length()
    shared = graph
    graph = ride = road_graph.walking(graph, s, t)                       # a few metres against a one-way street at either end
    base, dist_s = road_graph.shortest_tree(graph, s, t)                 # the route and the distances from s: one Dijkstra
    if base is None:
        raise NoRouteError("No road connects the start and the destination.", "not_connected")
    base_length = float(graph.length[base[1]].sum())
    max_detour = detour_limit(base_length, max_detour, max_extra_m)
    reach = (1 + max_detour) * base_length                  # no node farther than this from s or t can be on an allowed route
    # dist_s goes beyond reach (it was needed to find t); a node that far is outside the ellipse all the same
    ellipse = road_graph.ellipse_mask(graph, dist_s, road_graph.distances(graph, t, reach, reverse=True), base_length, max_detour)
    allowed = np.flatnonzero(ellipse)
    cells = _nearest_first(graph, graph.edge_cells(allowed), graph.route_coords(*base))
    if ride is not shared:
        road_graph.release(ride)                                         # the matrices are only needed up to here
    return Prepared(s, t, (s_m, t_m), base[0], base[1], base_length, allowed, cells, max_detour, graph=graph)


def _need_loop_length() -> NoRouteError:
    return NoRouteError("The start and the end are the same place. Say how far you want to ride, or add a stop, to get a loop.",
                        "need_loop_length")


class _Plain:
    """road_graph.shortest_path over fixed edges, shaped like Network.path (for the base route of a ride through points)."""

    def __init__(self, graph: Graph, edge_ids):
        self.graph, self.ids = graph, np.asarray(edge_ids, dtype=np.int64)

    def path(self, cost, a, b, bound=np.inf):
        if a == b:
            return [a], []
        return road_graph.shortest_path(self.graph, cost, a, b, self.ids)


def prepare_through(graph: Graph, points, max_detour: float | None = None, max_extra_m: float | None = None) -> Prepared:
    """A ride through points (lon, lat): the start, the via points, the end (the start again for a loop).

    The base route is the ride at s = 0: its legs one after the other, each leg priced with the penalty for the roads the earlier
    ones used (loops.ride_path), so a loop's way back is already a different road. Its length B replaces the shortest route's:
    the extra length allowed is detour_limit(B). A leg may use all of it, so leg i may be as long as its plain shortest route
    plus (1 + detour) x B - L0 (L0: the plain legs together); the allowed edges are those of these ellipses."""
    nodes = loops.snap_all(graph, points)
    s, t = nodes[0], nodes[-1]
    snap_m = (graph.snap(*points[0])[1], graph.snap(*points[-1])[1])
    shared = graph
    pairs = list(zip(nodes[:-1], nodes[1:]))
    for step in road_graph.WALK_STEPS:            # a start or a via point inside a one-way maze: walk farther until the legs connect
        graph = ride = road_graph.walking(shared, s, t, step * road_graph.WALK_M, via=nodes[1:-1])
        plain, forward, bases = [], [], []
        for a, b in pairs:
            if a == b:
                plain.append(0.0), forward.append(None), bases.append(([a], []))
                continue
            base, dist = road_graph.shortest_tree(graph, a, b)
            if base is None:
                break
            plain.append(float(graph.length[base[1]].sum())), forward.append(dist), bases.append(base)
        else:
            break
        if ride is not shared:
            road_graph.release(ride)
    else:
        raise NoRouteError("No road connects these points.", "not_connected")
    total = sum(plain)
    if not total:                                                # every point snaps to the same node
        raise _need_loop_length()

    def region(reach_of) -> np.ndarray:
        mask = np.zeros(graph.m, bool)
        for (a, b), p, dist in zip(pairs, plain, forward):
            if dist is not None:
                reach = reach_of(p)
                mask |= road_graph.ellipse_mask(graph, dist, road_graph.distances(graph, b, reach, reverse=True), p, reach / p - 1)
        return np.flatnonzero(mask)

    around = region(lambda p: 2 * p + 1000.0)                    # roomy enough for the base ride
    made = loops.ride_path(_Plain(graph, around), graph, graph.length, nodes, loops.Pricer(graph, around, nodes))
    if made is None:                                              # (cannot happen: the plain legs lie inside it)
        made = (([nodes[0]] + [x for n, _ in bases for x in n[1:]], [e for _, es in bases for e in es]), [list(es) for _, es in bases])
    (base_nodes, base_edges), legs = made
    base_length = float(graph.length[base_edges].sum())
    max_detour = detour_limit(base_length, max_detour, max_extra_m)
    extra = (1 + max_detour) * base_length - total
    allowed = region(lambda p: p + extra)
    pricer = loops.Pricer(graph, allowed, nodes)
    base_shape = loops.shape(graph, pricer, legs, base_nodes)
    cells = _nearest_first(graph, graph.edge_cells(allowed), graph.route_coords(base_nodes, base_edges))
    if ride is not shared:
        road_graph.release(ride)
    return Prepared(s, t, snap_m, base_nodes, base_edges, base_length, allowed, cells, max_detour, graph=graph,
                    anchors=tuple(nodes), base_legs=tuple(tuple(leg) for leg in legs), base_shape=base_shape)


def loop_ok(c: Candidate, loop_m: float, strict: bool = True, min_roundness: float = loops.MIN_ROUNDNESS) -> bool:
    """A loop worth offering: about the length asked for and, when strict, not close to itself and round enough."""
    if abs(c.length_m / loop_m - 1) > loops.LOOP_TOLERANCE:
        return False
    if not strict:          # the second choice: not round, but never the way out again
        return (c.close or 0.0) <= 2.5 * loops.MAX_CLOSE
    return (c.close or 0.0) <= loops.MAX_CLOSE and (c.roundness or 0.0) >= min_roundness


def _place_loops(graph: Graph, s: int, allowed: np.ndarray, edge_mis: np.ndarray, loop_m: float) -> list[Candidate]:
    """place_loops.through_places as Candidates."""
    out = []
    for nodes, edges, anchors, (close, roundness) in place_loops.through_places(graph, s, allowed, edge_mis, loop_m):
        c = _candidate(graph, (nodes, edges), edge_mis, place_loops.LEG_S)
        c.close, c.roundness, c.anchors = close, roundness, anchors
        out.append(c)
    return out


def _cleaned(graph: Graph, roads: place_loops.Roads, c: Candidate, edge_mis: np.ndarray) -> Candidate:
    """c without its spurs and tails (place_loops.trim and untail): a new Candidate, or c itself when nothing is cut. The share
    close to itself is kept (loops.shape measures it between legs, which a cut no longer has); the roundness is measured again
    when a tail is cut."""
    edges, nodes, _ = place_loops.trim(c.edges, c.nodes, [0] * len(c.edges))
    if not edges:
        return c
    roundness = c.roundness
    cut_nodes, cut_edges = place_loops.untail(graph, roads, nodes, edges)
    if cut_edges and cut_edges != edges:
        nodes, edges = cut_nodes, cut_edges
        roundness = None
        if len(nodes) > 3 and nodes[0] == nodes[-1]:
            x, y = graph.lon[nodes] * graph.kx, graph.lat[nodes] * graph.ky
            area = 0.5 * abs(float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1])))
            roundness = 4 * np.pi * area / float(graph.length[edges].sum()) ** 2
    if edges == c.edges:
        return c
    out = _candidate(graph, (nodes, edges), edge_mis, c.sensitivity)
    out.close, out.roundness, out.anchors = c.close, roundness, c.anchors
    return out


def _choose_loops(graph: Graph, base: Candidate, pool: list[Candidate], loop_m: float) -> list[Candidate]:
    """Up to WANTED_OPTIONS loops, distinct as routes: first the ones about the right length that do not run close to or
    beside themselves (place_loops.MAX_DOUBLED) and are round enough, then the ones that are merely not the way out again;
    each time the best fitting first, less what its longest tail costs (place_loops.tail_cost)."""
    fit = {id(c): c.match - place_loops.tail_cost(graph, c.nodes, c.edges) for c in pool}
    chosen: list[Candidate] = []
    for strict in (True, False):
        ranked = sorted((c for c in pool if c is not base and loop_ok(c, loop_m, strict, place_loops.MIN_ROUNDNESS)),
                        key=lambda c: (-round(fit[id(c)], 3), -(c.roundness or 0.0)))
        if strict:
            ranked = [c for c in ranked if place_loops.doubled(graph, c.nodes, c.edges) <= place_loops.MAX_DOUBLED]
        for c in ranked:
            if len(chosen) < WANTED_OPTIONS and all(c is not o for o in chosen) and _distinct(graph, c, [base, *chosen]):
                chosen.append(c)
    return chosen


def prepare_loop(graph: Graph, start: tuple[float, float], loop_m: float) -> Prepared:
    """A loop of about loop_m metres from one point: loops.HEADINGS rides (see loops.py), each through the corners of a polygon
    that lies in another direction. The base route is the roundest of them at s = 0 that has about the right length and does not
    run close to itself; the Network over all the headings is kept in the Prepared for search(). When no polygon has the length
    (water, a dead end or a barrier around the start) and PLACE_LOOPS is on, the base route is a loop through places spread
    over the area (place_loops.py, without a preference)."""
    s, s_m, _, _ = road_graph.snap_points(graph, start, start)
    shared = graph
    graph = ride = road_graph.walking(graph, s, s)
    sx, sy = graph.lon[s] * graph.kx, graph.lat[s] * graph.ky
    near = np.array(graph.tree.query_ball_point([sx, sy], loops.search_radius(loop_m)), dtype=np.int64)
    inside = np.zeros(graph.n, bool)
    inside[near] = True
    allowed = np.flatnonzero(inside[graph.u] & inside[graph.v])
    near_tree = cKDTree(np.c_[graph.lon[near] * graph.kx, graph.lat[near] * graph.ky])
    rides = [(s, *vias, s) for h in range(loops.HEADINGS) if (vias := loops.corners(graph, near, near_tree, s, loop_m, h))]
    network = road_graph.Network(graph, allowed, keep=sorted({n for r in rides for n in r}))
    pricer = loops.Pricer(graph, allowed)
    zero = {}
    for anchors in rides:
        made = loops.ride_path(network, graph, graph.length, anchors, pricer.for_anchors(anchors))
        if made is not None:
            path, legs = made
            zero[anchors] = (path, legs, loops.shape(graph, pricer.for_anchors(anchors), legs, path[0]))
    if not zero:
        raise NoRouteError("No loop starts here.", "not_connected")
    scored = []
    for anchors, (path, legs, (close, roundness)) in zero.items():
        c = Candidate(path[0], path[1], float(graph.length[path[1]].sum()), 1.0, close=close, roundness=roundness)
        scored.append((c, anchors, legs))
    ok = [x for x in scored if loop_ok(x[0], loop_m)] or [x for x in scored if loop_ok(x[0], loop_m, strict=False)]
    if not ok and PLACE_LOOPS:          # no polygon has the length: a loop through places spread over the area
        flat = np.zeros(graph.m)
        roads = place_loops.Roads(graph, allowed)
        made = [_cleaned(graph, roads, c, flat) for c in _place_loops(graph, s, allowed, flat, loop_m)]
        fits = ([c for c in made if loop_ok(c, loop_m, min_roundness=place_loops.MIN_ROUNDNESS)]
                or [c for c in made if loop_ok(c, loop_m, strict=False)])
        ok = [(c, c.anchors, (tuple(c.edges),)) for c in fits]
        scored += [(c, c.anchors, (tuple(c.edges),)) for c in made]
    if not ok:              # water, a dead end or a barrier around the start: every direction gives a loop of another length
        nearest = min((x[0].length_m for x in scored), key=lambda m: abs(m / loop_m - 1))
        raise NoRouteError(f"No loop of about {loop_m / 1000:.0f} km starts here; the closest one is {nearest / 1000:.0f} km. "
                           "Try another length or start.", "no_loop", loop_m=round(loop_m), closest_m=round(nearest))
    best, anchors, legs = max(ok, key=lambda x: ((x[0].roundness or 0.0) * (1 - (x[0].close or 0.0)), -abs(x[0].length_m / loop_m - 1)))
    cells = _nearest_first(graph, graph.edge_cells(allowed), graph.route_coords(best.nodes, best.edges))
    if ride is not shared:
        road_graph.release(ride)
    return Prepared(s, s, (s_m, s_m), best.nodes, best.edges, best.length_m, allowed, cells, (1 + loops.LOOP_TOLERANCE) / (1 - loops.LOOP_TOLERANCE) - 1, graph=graph,
                    anchors=anchors, base_legs=tuple(tuple(leg) for leg in legs), base_shape=(best.close, best.roundness),
                    rides=tuple(zero), loop_m=loop_m, network=network, pricer=pricer, zero=zero)


def _nearest_first(graph: Graph, cells: np.ndarray, route: list[list[float]]) -> np.ndarray:
    """Order cells by the distance from their centre to the shortest route, so predictions spread outwards from it."""
    if not len(cells):
        return cells
    centres = np.array([h3.cell_to_latlng(graph.cell_list[i]) for i in cells])          # (lat, lon)
    line = np.array(route) * [graph.kx, graph.ky]                                        # (lon, lat) -> metres
    # Points every 20 m along the route, so a long straight segment is measured along its length, not only at its ends.
    tree = cKDTree(_densify(line, np.arange(len(line) - 1), 20) if len(line) > 1 else line)
    dist, _ = tree.query(np.c_[centres[:, 1] * graph.kx, centres[:, 0] * graph.ky])
    return cells[np.argsort(dist, kind="stable")]


# ---------- Preference -> mismatch ----------

# The part of the reference the 0..1 match spans: below the 2nd percentile is mismatch 1, above the 98th is 0. Measured
# against the country-wide yardstick, 10..90 put up to 45 % of Greater Boston's cells at the top for shade (none could be
# told apart); 2..98 leaves 14 % there, and routes detour less (docs/routing/baseline-experiment.md).
STRETCH = (2, 98)


def split_preference(weights: np.ndarray) -> tuple[np.ndarray, float]:
    """(direction, intensity): direction = weights / max|weights|, intensity = max|weights| (0 when there is no preference)."""
    intensity = float(np.max(np.abs(weights))) if len(weights) else 0.0
    return (weights / intensity if intensity > 0 else weights), intensity


def cell_mismatch(X: np.ndarray, direction: np.ndarray, must_have: list[int], reference: np.ndarray | None = None) -> np.ndarray:
    """Raw scores (cells, dims) -> mismatch in [0, 1] per cell (0 = best for this preference); NaN rows stay NaN.

    Cells are standardized against the reference scores (the app passes the model's yardstick, api/yardstick.py), or
    against the scored cells of X when there is none. The weighted sum is then stretched so the STRETCH[0] percentile of
    the reference is mismatch 1 and the STRETCH[1] percentile is 0, which keeps the cost scale of s the same from request
    to request. With a reference, a cell's mismatch does not depend on the other cells in X, so it can be computed batch
    by batch."""
    base = X if reference is None else reference
    base = base[~np.isnan(base).any(axis=1)]
    scored = ~np.isnan(X).any(axis=1)
    out = np.full(len(X), np.nan)
    if len(base) < 2 or not scored.any():
        return out
    _, mu, sigma = score_math.standardize(base, np.full(X.shape[1], score_math.PLACEHOLDER_RMSE))

    def weighted(M):
        return np.clip((M - mu) / sigma, -score_math.Z_CLIP, score_math.Z_CLIP) @ direction

    lo, hi = np.percentile(weighted(base), STRETCH)
    t = weighted(X[scored])
    out[scored] = 0.0 if hi - lo < 1e-9 else 1 - np.clip((t - lo) / (hi - lo), 0, 1)
    for d in must_have:
        out[scored & (X[:, d] < score_math.MUST_HAVE_MIN)] = 1.0
    return out


def edge_mismatch(graph: Graph, cell_mis: np.ndarray) -> np.ndarray:
    """Mean mismatch of the cells under each edge. cell_mis is indexed like graph.cell_list (NaN = unscored)."""
    values = np.where(np.isnan(cell_mis), MISSING_MISMATCH, cell_mis)[graph.flat]
    return np.add.reduceat(values, graph.ptr[:-1]) / np.diff(graph.ptr)


# ---------- Routes ----------

def _candidate(graph: Graph, path, edge_mis: np.ndarray, sensitivity: float = 0.0) -> Candidate:
    nodes, edges = path
    length = float(graph.length[edges].sum())
    return Candidate(nodes, edges, length, float(1 - (graph.length[edges] * edge_mis[edges]).sum() / length), sensitivity)


def recommend(intensity: float, available: list[str]) -> str:
    """Strong wishes recommend the preference-first route, mild ones the efficient route; the closest one offered wins."""
    wanted = 0 if intensity <= 0.4 else 1 if intensity <= 0.8 else 2
    if not available:
        return "shortest"
    return min(available, key=lambda name: (abs(OPTION_NAMES.index(name) - wanted), OPTION_NAMES.index(name)))


def _densify(xy: np.ndarray, first: np.ndarray, spacing: float) -> np.ndarray:
    """Points along the pieces xy[i] -> xy[i + 1] (i in first), at most `spacing` apart, piece by piece: the same numbers
    as np.vstack([np.linspace(a, b, max(2, int(np.hypot(*(b - a)) // spacing) + 1)) for each piece]), computed the way
    np.linspace computes them, without a Python loop."""
    a, b = xy[first], xy[first + 1]
    d = b - a
    n = np.maximum(2, (np.hypot(d[:, 0], d[:, 1]) // spacing).astype(np.int64) + 1)
    div = n - 1
    piece = np.repeat(np.arange(len(first)), n)
    ends = np.cumsum(n)
    i = (np.arange(ends[-1] if len(ends) else 0) - np.repeat(ends - n, n)).astype(float)
    step = d / div[:, None]
    zero = (step == 0).any(axis=1)                       # np.linspace divides first when a step is 0 (denormals)
    y = np.where(zero[piece][:, None], (i / div[piece])[:, None] * d[piece], i[:, None] * step[piece])
    y += a[piece]
    y[ends - 1] = b                                      # np.linspace sets the end point exactly
    return y


def _points(graph: Graph, route: Candidate) -> np.ndarray:
    """The route as points at most 25 m apart, in metres (computed once per route)."""
    if route.points is None:
        edges = np.asarray(route.edges, dtype=np.int64)
        ptr = graph.coords.ptr
        size = ptr[edges + 1] - ptr[edges]                       # numbers per edge: 2 per point
        flat = np.repeat(ptr[edges] - np.r_[0, np.cumsum(size)[:-1]], size) + np.arange(int(size.sum()))
        xy = graph.coords.values[flat].reshape(-1, 2) * [graph.kx, graph.ky]
        last = np.cumsum(size // 2) - 1                          # the last point of each edge: no piece starts there
        first = np.setdiff1d(np.arange(len(xy) - 1), last, assume_unique=True)
        route.points = _densify(xy, first, 25)
    return route.points


def _tree(graph: Graph, route: Candidate) -> cKDTree:
    if route.tree is None:
        route.tree = cKDTree(_points(graph, route))
    return route.tree


def _overlap(graph: Graph, a: Candidate, b: Candidate) -> float:
    """Share of the shorter route that runs within NEAR_M of the other one (1 = it lies along the other route)."""
    known = a.overlaps.get(id(b))           # (the other route, its overlap): holding the route keeps its id unique
    if known is not None and known[0] is b:
        return known[1]
    short, long_ = (a, b) if a.length_m <= b.length_m else (b, a)
    distance, _ = _tree(graph, long_).query(_points(graph, short), distance_upper_bound=NEAR_BOUND)
    value = float((distance <= NEAR_M).mean())
    a.overlaps[id(b)], b.overlaps[id(a)] = (b, value), (a, value)
    return value


def _distinct(graph: Graph, candidate: Candidate, others: list[Candidate], max_overlap: float = MAX_OVERLAP) -> bool:
    return all(_overlap(graph, candidate, o) < max_overlap for o in others)


def _in_order(c: Candidate, routes: list[Candidate], base_match: float) -> bool:
    """c keeps the options in order (longer = fits better) among the routes that fit better than the shortest one
    (base_match). A route that fits no better than the shortest one only offers other streets."""
    if c.match <= base_match + MIN_GAIN:
        return True
    return all((c.length_m - o.length_m) * (c.match - o.match) > 0 for o in routes if o.match > base_match + MIN_GAIN)


def _worth_it(shortest: Candidate, routes: list[Candidate], base_length: float) -> list[Candidate]:
    """The routes worth their length, shortest first: each fits better than the one kept before it (the shortest route
    first) by MIN_GAIN, and by MIN_GAIN_PER_DETOUR for every unit of detour it adds."""
    kept, last = [], shortest
    for c in sorted(routes, key=lambda c: (c.length_m, -c.match)):
        if c.match >= last.match + max(MIN_GAIN, MIN_GAIN_PER_DETOUR * (c.length_m - last.length_m) / base_length):
            kept.append(c)
            last = c
    return kept


def _select(graph: Graph, shortest: Candidate, improving: list[Candidate], base_length: float, max_detour: float,
            best_then_short: bool = False) -> list[Candidate]:
    """Up to WANTED_OPTIONS routes that fit the preference better than the shortest one, spread over the allowed extra length.

    Every option is clearly different from the shortest route and from the others (overlap below MAX_OVERLAP), and no option
    is beaten by another on both length and match: sorted by length the options also rise in match, so each step up in
    length buys a better match.
    best_then_short: the budgets in the order 100 %, 20 %, 50 % (default: largest first). A ride through points: a route
    with one leg through a stretch of good road often contains a shorter option, and the middle budget would shut it out."""
    chosen: list[Candidate] = []

    def fits(c):
        return (_distinct(graph, c, [shortest, *chosen])
                and all((c.length_m - o.length_m) * (c.match - o.match) > 0 and abs(c.length_m - o.length_m) >= MIN_LENGTH_STEP * base_length
                        for o in chosen))

    fractions = (TIER_FRACTIONS[-1], *TIER_FRACTIONS[:-1]) if best_then_short else tuple(reversed(TIER_FRACTIONS))
    for fraction in fractions:   # the best route within each budget, the largest budget first: the best route is never shut out by a similar, worse one
        limit = (1 + fraction * max_detour) * base_length + 1e-6
        pool = [c for c in improving if c.length_m <= limit and fits(c)]
        if pool:
            chosen.append(max(pool, key=lambda c: (round(c.match, 6), -c.length_m)))
    while len(chosen) < WANTED_OPTIONS:         # still short: add the route whose length differs most from the chosen ones
        pool = [c for c in improving if fits(c)]
        if not pool:
            break
        chosen.append(max(pool, key=lambda c: min((abs(c.length_m - o.length_m) for o in chosen), default=c.length_m)))
    return chosen


def _fill(graph: Graph, prep: Prepared, edge_mis: np.ndarray, shortest: Candidate, chosen: list[Candidate],
          network: road_graph.Network | None = None, path_fn=None, accept=None) -> list[Candidate]:
    """Routes that merely differ (_alternatives), enough to fill chosen up to WANTED_OPTIONS: lengths spread out first, then
    without the spacing, then (a short trip in a tight street grid) routes that look more alike (RELAXED_OVERLAP)."""
    added: list[Candidate] = []
    for step, max_overlap in ((MIN_LENGTH_STEP, MAX_OVERLAP), (0.0, MAX_OVERLAP), (0.0, RELAXED_OVERLAP)):
        need = WANTED_OPTIONS - len(chosen) - len(added)
        if need > 0:
            added += _alternatives(graph, prep, edge_mis, [shortest, *chosen, *added], need, step, max_overlap, network, path_fn, accept)
    return added


def _alternatives(graph: Graph, prep: Prepared, edge_mis: np.ndarray, taken: list[Candidate], need: int, min_step: float = 0.0,
                  max_overlap: float = MAX_OVERLAP, network: road_graph.Network | None = None, path_fn=None, accept=None) -> list[Candidate]:
    """Different routes inside the detour limit (penalty method): the roads of the routes taken so far get more expensive,
    so the next shortest path goes elsewhere. They still lean towards the preference through the edge costs.

    For each route the penalty grows until the path is different enough (MAX_OVERLAP); the gentlest penalty that works is
    kept, so the route stays as short and as close to the preference as it can. A route that is too long is dropped.
    min_step: the new route must differ in length from every route taken by this fraction of the shortest route.
    max_overlap: how far the new route may run along any route taken.
    network: the Network of prep.allowed, when the caller has built it already.
    path_fn: finds the route for a cost instead of network.path from s to t (a ride through points).
    accept: a route is added only if accept(route) (a ride through points: it does not run along itself)."""
    if path_fn is None:
        network = network or road_graph.Network(graph, prep.allowed, keep=(prep.s, prep.t))
    limit = (1 + prep.max_detour) * prep.base_length + 1e-6
    base_cost = graph.length * (1 + ALTERNATIVE_SENSITIVITY * edge_mis)
    used = np.zeros(graph.m)                                     # how many routes taken so far use each edge
    for c in taken:
        used[c.edges] += 1
    found: list[Candidate] = []
    seen = [c.edges for c in taken]                              # routes over these edges: bounds for Dijkstra
    while len(found) < need:
        for factor in PENALTIES:
            cost = base_cost * factor ** used
            path = path_fn(cost) if path_fn else network.path(cost, prep.s, prep.t, _bound(cost, seen))
            if path is None:
                return found
            seen.append(path[1])
            candidate = _candidate(graph, path, edge_mis, ALTERNATIVE_SENSITIVITY)
            if candidate.length_m <= limit and (accept is None or accept(candidate)) and all(_overlap(graph, candidate, c) < max_overlap
                                                   and abs(candidate.length_m - c.length_m) >= min_step * prep.base_length for c in taken + found) \
                    and _in_order(candidate, taken[1:] + found, taken[0].match):
                found.append(candidate)
                used[candidate.edges] += 1
                break
        else:
            return found                                          # no penalty gives another route inside the limit
    return found


def _sweep(graph: Graph, network: road_graph.Network, prep: Prepared, edge_mis: np.ndarray, known, base: np.ndarray | None = None,
           slope: np.ndarray | None = None) -> list:
    """The cheapest route (nodes, edges) or None for every sensitivity, in SENSITIVITIES order, with fewer Dijkstras than
    sensitivities.

    A route costs length + s x (length x mismatch): a straight line in s. The cheapest cost over all routes, the lowest
    of these lines, is therefore concave in s, and a route that is the cheapest at two sensitivities is the cheapest at
    every one between them. So the routes of the first and the last sensitivity are found first, an interval whose two
    ends have different routes is halved, and the sensitivities inside an interval whose ends have the same route get
    that route without a search. known: routes (edge lists) from s to t, for the bounds of Dijkstra. base, slope: an edge
    costs base + s x slope instead (refine() adds a toll off the original route to the length), still a straight line in s."""
    n = len(SENSITIVITIES)
    paths, routes = [None] * n, list(known)

    def at(i):
        cost = graph.length * (1 + SENSITIVITIES[i] * edge_mis) if base is None else base + SENSITIVITIES[i] * slope
        paths[i] = network.path(cost, prep.s, prep.t, _bound(cost, routes))
        if paths[i] is not None:
            routes.append(paths[i][1])

    at(0)
    at(n - 1)
    todo = [(0, n - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        a, b = paths[i], paths[j]
        if (a is None and b is None) or (a is not None and b is not None and a[1] == b[1]):
            paths[i + 1:j] = [a] * (j - i - 1)
            continue
        mid = (i + j) // 2
        at(mid)
        todo += [(mid, j), (i, mid)]
    return paths


def _bound(cost: np.ndarray, routes) -> float:
    """The cost of the cheapest of these routes (edge lists from s to t): Dijkstra need not look beyond it."""
    return min((road_graph.route_cost(cost, edges) for edges in routes), default=np.inf)


def _name(options: list[Candidate]) -> dict[str, Candidate]:
    """Name the options: the best match is 'preferred', the one adding the least length 'efficient', the other 'balanced'."""
    if len(options) == 1:
        return {"balanced": options[0]}
    if not options:
        return {}
    best = max(options, key=lambda c: (round(c.match, 6), -c.length_m))
    rest = sorted((c for c in options if c is not best), key=lambda c: c.length_m)
    named = {"preferred": best, "efficient": rest[0]}
    if len(rest) > 1:
        named["balanced"] = rest[1]
    return {name: named[name] for name in OPTION_NAMES if name in named}


def _measure(graph: Graph, prep: Prepared, X: np.ndarray, weights: np.ndarray, must_have, reference):
    """(intensity, mismatch of prep.cells, mismatch of every edge, the shortest route as a Candidate)."""
    direction, intensity = split_preference(weights)
    cell_mis = np.full(len(graph.cell_list), np.nan)
    mismatch = cell_mismatch(X, direction, list(must_have), reference) if intensity > 0 else np.full(len(X), 0.0)
    cell_mis[prep.cells] = mismatch
    edge_mis = edge_mismatch(graph, cell_mis)
    base = _candidate(graph, (prep.base_nodes, prep.base_edges), edge_mis)
    if prep.anchors:
        base.close, base.roundness = prep.base_shape
        base.anchors = prep.anchors
    return intensity, mismatch, edge_mis, base


def shortest_only(graph: Graph, prep: Prepared, X: np.ndarray, weights: np.ndarray, must_have: list[int] = (),
                  reference: np.ndarray | None = None) -> SearchResult:
    """The shortest route alone, its match measured as in search(), without searching: for a place where too few cells
    have a score to tell routes apart."""
    intensity, mismatch, _, shortest = _measure(graph, prep, X, weights, must_have, reference)
    return SearchResult(shortest, {}, "shortest", intensity, mismatch, [shortest])


def search(graph: Graph, prep: Prepared, X: np.ndarray, weights: np.ndarray, must_have: list[int] = (),
           reference: np.ndarray | None = None, add_alternatives: bool = False) -> SearchResult:
    """X: raw predicted scores for prep.cells (NaN rows = no prediction); weights: one per dimension, in -1..1.

    reference: raw scores that cells are measured against (the app: the model's yardstick; default: the scored cells of X).
    add_alternatives: when fewer than WANTED_OPTIONS different routes fit the preference, add routes that merely differ
    (see _alternatives). A ride also gets routes through the stretches of road that fit best (attractors.py, USE_ATTRACTORS),
    which the sweep never takes when reaching them costs more plain road than they save; a ride through points gets them one
    leg at a time (attractors.through_legs)."""
    intensity, mismatch, edge_mis, shortest = _measure(graph, prep, X, weights, must_have, reference)
    if prep.rides:
        return _search_loops(graph, prep, edge_mis, shortest, mismatch, intensity)
    if intensity == 0:
        return SearchResult(shortest, {}, "shortest", 0.0, mismatch, [shortest])

    # The cheapest route for every sensitivity, all over the same edges (one Network); identical routes are kept once.
    found = {tuple(shortest.edges): shortest}
    path_fn = legs_of = accept = fill_ins = None
    too_close = np.inf
    limit = (1 + prep.max_detour) * prep.base_length + 1e-6

    # The ellipse keeps every road within reach of a route inside the limit, not every way of joining them: at a high s a
    # route can wander from road to road and end up longer than the limit. Such routes are never offered.
    def improves(c):
        return c.match > shortest.match + MIN_GAIN and c.length_m <= limit and (c.close or 0.0) <= too_close

    if prep.anchors:        # a ride through points: its legs one after the other (loops.ride_path), no bisection
        network = prep.network or road_graph.Network(graph, prep.allowed, keep=prep.anchors)
        pricer = (prep.pricer or loops.Pricer(graph, prep.allowed)).for_anchors(prep.anchors)
        shortest.close, shortest.roundness = prep.base_shape
        legs_of = {id(shortest.edges): list(prep.base_legs)}

        def path_fn(cost):
            made = loops.ride_path(network, graph, cost, prep.anchors, pricer)
            if made is None:
                return None
            legs_of[id(made[0][1])] = made[1]
            return made[0]

        def with_shape(c):
            if c.close is None:
                c.close, c.roundness = loops.shape(graph, pricer, legs_of[id(c.edges)], c.nodes)
            return c

        rides = {0.0: (list(shortest.nodes), [list(leg) for leg in prep.base_legs])}    # s -> the ride at s and its legs
        for s in RIDE_SENSITIVITIES:
            path = path_fn(graph.length * (1 + s * edge_mis))
            if path is None:
                continue
            rides[s] = (list(path[0]), [list(leg) for leg in legs_of[id(path[1])]])
            if tuple(path[1]) not in found:
                found[tuple(path[1])] = with_shape(_candidate(graph, path, edge_mis, s))
        # a route that runs along itself (the way back is the way out) is not offered, unless the base ride does so as well
        too_close = max(loops.MAX_CLOSE, (shortest.close or 0.0) + 0.05)
        accept = lambda c: with_shape(c).close <= too_close
        if USE_ATTRACTORS:
            long_ride = prep.max_detour <= SHORT_OPTIONS_MIN_DETOUR
            if add_alternatives and not long_ride:
                # The options of the sweep alone, filled up, stay candidates: a route with one leg through a stretch is often
                # longer and runs along one of them, and would shut it out of the options (_distinct). The fill-ins made here
                # are the ones the options are filled up from below (no second search).
                first = _select(graph, shortest, [c for c in found.values() if improves(c)], prep.base_length, prep.max_detour)
                fill_ins = _fill(graph, prep, edge_mis, shortest, first, network, path_fn, accept)
                for c in fill_ins:
                    found.setdefault(tuple(c.edges), c)
            for nodes, edges, s, legs in attractors.through_legs(graph, prep.anchors, rides, prep.allowed, edge_mis, limit,
                                                                 LONG_RIDE_MAX_VIA if long_ride else None):
                if tuple(edges) not in found:
                    c = _candidate(graph, (nodes, edges), edge_mis, s)
                    legs_of[id(c.edges)] = legs
                    found[tuple(edges)] = with_shape(c)
    else:
        network = road_graph.Network(graph, prep.allowed, keep=(prep.s, prep.t))
        for s, path in zip(SENSITIVITIES, _sweep(graph, network, prep, edge_mis, [shortest.edges])):
            if path is not None and tuple(path[1]) not in found:
                found[tuple(path[1])] = _candidate(graph, path, edge_mis, s)
        if USE_ATTRACTORS:
            # The sweep minimises the metres that do not fit, so it never goes out of its way to a few roads that do: routes
            # through those roads are made apart (see attractors.py)
            for nodes, edges, s in attractors.routes(graph, prep.s, prep.t, prep.allowed, edge_mis, limit):
                if tuple(edges) not in found:
                    found[tuple(edges)] = _candidate(graph, (nodes, edges), edge_mis, s)

    chosen = _select(graph, shortest, [c for c in found.values() if improves(c)], prep.base_length, prep.max_detour,
                     best_then_short=bool(prep.anchors) and USE_ATTRACTORS)
    candidates = list(found.values())
    if add_alternatives and fill_ins is not None:
        # a ride through points made its fill-ins before the attractor routes: fill up from those, the ones that differ by
        # MAX_OVERLAP first, then by RELAXED_OVERLAP
        for max_overlap in (MAX_OVERLAP, RELAXED_OVERLAP):
            for c in fill_ins:
                if (len(chosen) < WANTED_OPTIONS and not any(c is o for o in chosen)
                        and _distinct(graph, c, [shortest, *chosen], max_overlap) and _in_order(c, chosen, shortest.match)):
                    chosen.append(c)          # (a candidate already: it is in found)
    elif add_alternatives:
        # Fill up to three with routes that differ (penalty method). An added route that fits better than the shortest one
        # keeps the order of such options (_in_order: longer = fits better).
        extra = _fill(graph, prep, edge_mis, shortest, chosen, network, path_fn, accept)
        chosen += extra
        candidates += extra
    if prep.anchors:        # how close to itself each route runs, and how round it is
        for c in candidates + chosen:
            if c.close is None and id(c.edges) in legs_of:
                c.close, c.roundness = loops.shape(graph, pricer, legs_of[id(c.edges)], c.nodes)
    options = _name(chosen)
    # judged on what is offered, so the flag never contradicts the numbers shown (an added route can fit better too)
    improved = any(c.match > shortest.match + MIN_GAIN for c in chosen)
    worth = _worth_it(shortest, list(options.values()), prep.base_length)
    return SearchResult(shortest, options, recommend(intensity, [n for n, c in options.items() if any(c is w for w in worth)]),
                        intensity, mismatch, candidates, improved)


# ---------- Refining a chosen route ----------
# A message after a route was chosen ("more water", "shorter") changes that route rather than planning again: on the same
# roads and scores, every metre off the original route pays a toll on top of the usual cost, so the routes found leave it
# only where another way fits the new wish better, more or less of it depending on the toll. Of these, the bigger change is
# the one that fits best, and the small change the one that leaves the original least while still gaining a fair share.
#
# The sweep alone seldom beats an original that was itself found through attractors: it keeps to roads that cost less than
# the ones they replace, so it never leaves the original to ride through a park beside it. Two things are added (not for
# "shorter"). Legs through the stretches that fit the new wish, nearest first, still paying the toll (attractors.near_ride).
# And joining: every route found leaves the original in a few places (departures), some of which gain and some lose, and
# on a long ride one local detour seldom moves the match of the whole ride by MIN_GAIN. So the departures that gain are put
# into the original together, one after the other (_joined): each step is a route of its own, from a few local changes to
# many, all on the original elsewhere.

REFINE_TOLLS = (0.25, 1.0, 4.0)     # what a metre off the original costs on top of its length: each toll gives its own routes
REFINE_SMALL_SHARE = 0.4            # the small change gains at least this share of what the best route keeping the original gains
REFINE_SMALL_CHANGE = 0.05          # ... and leaves this share of the original's length or more, when some route does (0.25 and
                                    # no floor: small changes of a few hundred metres, too small to see on a long ride)
REFINE_KEEP = 0.4                   # ... and keeps at least this share of the original (on real rides the routes that gain most
                                    # often leave nearly all of it: they stay the bigger change)
REFINE_EXTRA = 0.15             # by default a refined route is at most this much longer than the original ...
REFINE_EXTRA_M = 5000.0         # ... and at most this many metres longer (the smaller one wins); never beyond the ride's own limit
REFINE_SHORTER = 0.97           # "shorter": at most this share of the original's length
REFINE_MIN_CHANGE_M = 150.0     # a refined route leaves the original for at least this many metres
REFINE_SENSITIVITIES = RIDE_SENSITIVITIES[::2]    # a ride through points, followed by via legs and joining: the sweep tries every
                                                  # other s (they find the rest; on real rides the same changes, in two thirds of
                                                  # the time). "shorter" has neither and keeps RIDE_SENSITIVITIES
REFINE_VIA_TOLLS = (4.0, 1.0)       # a leg through a stretch that fits (attractors.near_ride) is the cheapest under these tolls
REFINE_VIA_S = 16.0                 # ... plus this s x mismatch (good roads where cheap); the lowest toll and s = 0 seldom gain
REFINE_MAX_VIA = 96                 # via points tried per leg, the stretches nearest to the original first (48: on some long
                                    # rides no small change beside the bigger one; 128: no better than 96)
ON_ROUTE_M = 6.0                # a road is part of the original route when its ends and its middle lie this close to its line


class CannotRefine(ValueError):
    """The chosen route cannot be changed: a loop from a length, or a line that does not follow the ride's roads."""


@dataclass
class RefineResult:
    original: Candidate
    options: dict[str, Candidate]     # "efficient": the small change and "preferred": the bigger change, or one "balanced"; or none
    recommended: str                  # an option, or "shortest" (the original) when there is none
    intensity: float
    mismatch: np.ndarray              # per cell of Prepared.cells, under the new wish
    candidates: list[Candidate]       # every distinct route found, the original first
    limit_m: float                    # the longest a refined route may be
    changed_m: dict = field(default_factory=dict)    # id(route) -> metres of it off the original


def refine_limit(original_m: float, prep: Prepared, length: str = "same") -> float:
    """The longest a refined route may be: "same" REFINE_EXTRA / REFINE_EXTRA_M over the original, "longer" the ride's own
    limit (detour_limit, the same area that was scored), "shorter" REFINE_SHORTER of the original."""
    ride = (1 + prep.max_detour) * prep.base_length + 1e-6
    if length == "shorter":
        return min(ride, REFINE_SHORTER * original_m)
    if length == "longer":
        return ride
    return min(ride, original_m + min(REFINE_EXTRA * original_m, REFINE_EXTRA_M))


def _paths(graph: Graph, prep: Prepared, edges=None):
    """(network, path_fn(cost) -> (nodes, edges) or None, pricer) for the ride over these edges (default prep.allowed): from s
    to t, or through its points (loops.ride_path; pricer: its loops.Pricer, None from s to t). path_fn.legs keeps the legs of
    the routes it made: id(their edges) -> the edges of each leg."""
    if prep.rides:
        raise CannotRefine("A loop planned from a length cannot be changed yet. Describe the ride again instead.")
    edges = prep.allowed if edges is None else edges
    if not prep.anchors:
        network = road_graph.Network(graph, edges, keep=(prep.s, prep.t))

        def path_fn(cost):
            path = network.path(cost, prep.s, prep.t)
            if path is not None:
                path_fn.legs[id(path[1])] = [list(path[1])]
            return path
        path_fn.legs = {}
        return network, path_fn, None
    network = road_graph.Network(graph, edges, keep=prep.anchors) if edges is not prep.allowed or prep.network is None else prep.network
    pricer = (prep.pricer or loops.Pricer(graph, prep.allowed)).for_anchors(prep.anchors)

    def path_fn(cost):
        made = loops.ride_path(network, graph, cost, prep.anchors, pricer)
        if made is None:
            return None
        path_fn.legs[id(made[0][1])] = made[1]
        return made[0]
    path_fn.legs = {}
    return network, path_fn, pricer


def original_route(graph: Graph, prep: Prepared, coords, edge_mis: np.ndarray, path_fn=None) -> Candidate:
    """The chosen route, given as its line [[lon, lat], ...] (as the app received it), back on the ride's roads: the roads
    that lie along the line, joined from start to end. CannotRefine when the line does not follow this ride's roads."""
    line = np.asarray(coords, dtype=float) * [graph.kx, graph.ky]
    if len(line) < 2:
        raise CannotRefine("The chosen route has no line.")
    points = _densify(line, np.arange(len(line) - 1), 5)
    near = graph.tree.query_ball_point(points, ON_ROUTE_M)
    on_nodes = np.unique(np.fromiter((n for ns in near for n in ns), dtype=np.int64))
    edges = prep.allowed[np.isin(graph.u[prep.allowed], on_nodes) & np.isin(graph.v[prep.allowed], on_nodes)]
    on = np.zeros(graph.m, bool)
    if len(edges):                  # both ends on the line, and the middle too (not a side road between two of its points)
        middles = []
        for k in edges.tolist():
            xy = np.asarray(graph.coords[k], dtype=float).reshape(-1, 2)
            middles.append(xy[len(xy) // 2] if len(xy) > 2 else xy.mean(axis=0))
        dist, _ = cKDTree(points).query(np.asarray(middles) * [graph.kx, graph.ky], distance_upper_bound=ON_ROUTE_M + 1)
        on[edges[dist <= ON_ROUTE_M]] = True
    path = (path_fn or _paths(graph, prep)[1])(graph.length * np.where(on, 1.0, 1000.0))
    route = None if path is None else _candidate(graph, path, edge_mis)
    if route is not None:
        covered, _ = cKDTree(_points(graph, route)).query(points, distance_upper_bound=NEAR_BOUND)
        if (covered <= NEAR_M).mean() >= 0.9:
            return route
    raise CannotRefine("The chosen route does not follow this ride's roads. Plan the ride again.")


def _within(graph: Graph, prep: Prepared, limit: float) -> np.ndarray:
    """The ride's edges that lie on some route from s to t no longer than limit (the detour ellipse of the limit), so the
    search cannot pass over a fitting route inside the limit for a better one beyond it. Rides through points keep all."""
    if prep.anchors or limit >= (1 + prep.max_detour) * prep.base_length:
        return prep.allowed
    dist_s = road_graph.distances(graph, prep.s, limit)
    dist_t = road_graph.distances(graph, prep.t, limit, reverse=True)
    mask = road_graph.ellipse_mask(graph, dist_s, dist_t, prep.base_length, limit / prep.base_length - 1)
    return prep.allowed[mask[prep.allowed]]


def refine(graph: Graph, prep: Prepared, X: np.ndarray, weights: np.ndarray, coords, must_have: list[int] = (),
           reference: np.ndarray | None = None, length: str = "same", tolls=REFINE_TOLLS) -> RefineResult:
    """Change the chosen route (coords, its line) for a new wish (weights, must_have) and length ("same", "longer", "shorter").

    For each toll the sweep of sensitivities runs on the roads within refine_limit, an edge costing length x (1 + toll if it is
    off the original) + s x length x mismatch. Except for "shorter", legs through the stretches that fit the new wish are added
    (attractors.near_ride) and the departures that gain are joined (_joined; see above). The routes that leave the original for
    at least REFINE_MIN_CHANGE_M and fit the new wish better (for "shorter": are shorter) are the pool; refine_options picks
    from it. tolls=() only measures the original."""
    intensity, mismatch, edge_mis, _ = _measure(graph, prep, X, weights, must_have, reference)
    network, path_fn, pricer = _paths(graph, prep)
    original = original_route(graph, prep, coords, edge_mis, path_fn)
    limit = refine_limit(original.length_m, prep, length)
    shorter = length == "shorter"
    off = np.ones(graph.m)
    off[original.edges] = 0.0
    changed = {id(original): 0.0}
    found = {tuple(original.edges): original}
    legs_of = {id(original.edges): path_fn.legs[id(original.edges)]}       # id(a route's edges) -> the edges of each leg
    if tolls:
        edges = _within(graph, prep, limit)
        if edges is not prep.allowed:
            network, path_fn, pricer = _paths(graph, prep, edges)
        slope = graph.length * edge_mis
    detours = bool(tolls) and not shorter and USE_ATTRACTORS        # via legs and joining after the sweep
    for toll in tolls:
        base = graph.length * (1 + toll * off)
        if prep.anchors:
            sensitivities = REFINE_SENSITIVITIES if detours else RIDE_SENSITIVITIES
            paths = [path_fn(base + s * slope) for s in sensitivities]
        else:
            sensitivities, paths = SENSITIVITIES, _sweep(graph, network, prep, edge_mis, [original.edges], base, slope)
        for s, path in zip(sensitivities, paths):
            if path is not None and tuple(path[1]) not in found:
                c = found[tuple(path[1])] = _candidate(graph, path, edge_mis, s)
                changed[id(c)] = float((graph.length[path[1]] * off[path[1]]).sum())
                legs_of[id(c.edges)] = path_fn.legs[id(path[1])] if prep.anchors else [c.edges]
    if detours:
        legs = legs_of[id(original.edges)]
        too_close = np.inf
        if pricer is not None:          # a leg avoids the roads near the other legs, as when the ride was made (loops.ride_path)
            original.close, original.roundness = loops.shape(graph, pricer, legs, original.nodes)
            too_close = max(loops.MAX_CLOSE, original.close + 0.05)      # as in search(): not the way out again

        rejected = set()            # routes too close to themselves

        def add(nodes, route, s, new_legs):
            if tuple(route) in found or tuple(route) in rejected:
                return
            c = _candidate(graph, (nodes, route), edge_mis, s)
            if pricer is not None:
                c.close, c.roundness = loops.shape(graph, pricer, new_legs, nodes)
                if c.close > too_close:
                    rejected.add(tuple(route))
                    return
            found[tuple(route)] = c
            changed[id(c)] = float((graph.length[route] * off[route]).sum())
            legs_of[id(c.edges)] = new_legs

        factors = None
        if pricer is not None:
            factors = [pricer.factor([e for j, leg in enumerate(legs) if j != i for e in leg]) for i in range(len(legs))]
        costs = {(toll, REFINE_VIA_S): graph.length * (1 + toll * off) + REFINE_VIA_S * slope for toll in REFINE_VIA_TOLLS}
        for nodes, route, (_, s), new_legs in attractors.near_ride(graph, prep.anchors or (prep.s, prep.t), original.nodes, legs,
                                                                    edges, edge_mis, limit, costs, factors, REFINE_MAX_VIA):
            add(nodes, route, s, new_legs)
        for nodes, route, new_legs in _joined(graph, original, legs, [(c.nodes, legs_of[id(c.edges)]) for c in found.values()
                                                                        if c is not original], edge_mis, limit):
            add(nodes, route, 0.0, new_legs)
    pool = [c for c in found.values() if c is not original and c.length_m <= limit and changed[id(c)] >= REFINE_MIN_CHANGE_M
            and (c.length_m < original.length_m if shorter else c.match > original.match + MIN_GAIN)]
    options = refine_options(original, pool, changed, shorter)
    return RefineResult(original, options, next(iter(options), "shortest"), intensity, mismatch, list(found.values()), limit, changed)


class _Departure(NamedTuple):
    """Where a route leaves the original: from its node at position `first` of the original's leg `leg` to the one at `last`,
    over nodes and edges instead; d_length, d_mismatch: what that changes in the length and in sum(length x mismatch)."""
    leg: int
    first: int
    last: int
    nodes: tuple
    edges: tuple
    d_length: float
    d_mismatch: float


def _departures(graph: Graph, edge_mis: np.ndarray, original, routes) -> list[_Departure]:
    """The departures of these routes (nodes, the edges of each leg) from the original (nodes, the edges of each leg), each
    once. A leg is compared with the same leg of the original; one that rides the original's roads in another order gives none."""
    nodes, legs = original
    parts = attractors.leg_nodes(nodes, legs)
    on = []                     # per leg: its edges, and where each of its nodes lies along it
    for part, leg in zip(parts, legs):
        mask = np.zeros(graph.m, bool)
        mask[np.asarray(leg, dtype=np.int64)] = True
        where = {}
        for k, n in enumerate(part):
            where.setdefault(n, []).append(k)
        on.append((mask, where))
    found = {}
    for route_nodes, route_legs in routes:
        for i, (part, leg, new_part, new_leg) in enumerate(zip(parts, legs, attractors.leg_nodes(route_nodes, route_legs), route_legs)):
            if list(new_leg) == list(leg):
                continue
            mask, where = on[i]
            away = ~mask[np.asarray(new_leg, dtype=np.int64)]                # the edges off the original leg, in runs
            step = np.diff(np.r_[0, away.astype(np.int8), 0])
            mine, last = [], 0
            for k, j in zip(np.flatnonzero(step == 1).tolist(), np.flatnonzero(step == -1).tolist()):
                first = next((p for p in where.get(new_part[k], ()) if p >= last), None)      # leaves at node k, back at node j
                end = None if first is None else next((p for p in where.get(new_part[j], ()) if p >= first), None)
                if end is None:
                    break
                mine.append((first, end, tuple(new_part[k:j + 1]), tuple(new_leg[k:j])))
                last = end
            else:
                rebuilt, at = [], 0                  # the original leg with these departures put in must be the route's leg
                for first, end, _, edges in mine:
                    rebuilt += list(leg[at:first]) + list(edges)
                    at = end
                if rebuilt + list(leg[at:]) == list(new_leg):
                    for first, end, dn, de in mine:
                        if (i, first, end, de) not in found:
                            old = np.asarray(leg[first:end], dtype=np.int64)
                            new = np.asarray(de, dtype=np.int64)
                            found[(i, first, end, de)] = _Departure(
                                i, first, end, dn, de, float(graph.length[new].sum() - graph.length[old].sum()),
                                float(graph.length[new] @ edge_mis[new] - graph.length[old] @ edge_mis[old]))
    return list(found.values())


def _joined(graph: Graph, original: Candidate, legs, routes, edge_mis: np.ndarray, limit: float):
    """Routes made of the original and the departures of these routes that gain, joined one after the other: [(nodes, edges,
    legs)]. Twice: the departures that gain most first, and those that gain most per metre off the original first (the small
    changes). A departure joins when it does not overlap one joined before, keeps the route within the limit, raises its match
    and passes no node twice in a leg (two departures may cross); each step is a route."""
    departures = _departures(graph, edge_mis, (original.nodes, legs), routes)
    length, mis = original.length_m, (1 - original.match) * original.length_m
    gains = {id(d): mis / length - (mis + d.d_mismatch) / (length + d.d_length) for d in departures}
    gaining = [d for d in departures if gains[id(d)] > 0]
    parts = attractors.leg_nodes(original.nodes, legs)
    out, made = [], set()
    for key in (lambda d: -gains[id(d)], lambda d: -gains[id(d)] / max(float(graph.length[list(d.edges)].sum()), 1.0)):
        chosen, total, total_mis = [], length, mis
        for d in sorted(gaining, key=key):
            if total + d.d_length > limit or any(d.leg == c.leg and d.first < c.last and c.first < d.last for c in chosen):
                continue
            if (total_mis + d.d_mismatch) / (total + d.d_length) >= total_mis / total:
                continue
            route = _splice(parts, legs, chosen + [d])
            if any(len(set(part)) < len(part) for part in attractors.leg_nodes(route[0], route[2])):
                continue
            chosen.append(d)
            total, total_mis = total + d.d_length, total_mis + d.d_mismatch
            if tuple(sorted(map(id, chosen))) not in made:
                made.add(tuple(sorted(map(id, chosen))))
                out.append(route)
    return out


def _splice(parts, legs, chosen: list[_Departure]):
    """The original (the nodes and the edges of each leg) with these departures put in: (nodes, edges, legs)."""
    new_parts, new_legs = [], []
    for i, (part, leg) in enumerate(zip(parts, legs)):
        nodes, edges, at = [part[0]], [], 0
        for d in sorted((d for d in chosen if d.leg == i), key=lambda d: d.first):
            nodes += list(part[at + 1:d.first + 1]) + list(d.nodes[1:])
            edges += list(leg[at:d.first]) + list(d.edges)
            at = d.last
        new_parts.append(nodes + list(part[at + 1:]))
        new_legs.append(edges + list(leg[at:]))
    return [new_parts[0][0]] + [n for p in new_parts for n in p[1:]], [e for leg in new_legs for e in leg], new_legs


def refine_options(original: Candidate, pool: list, changed: dict, shorter: bool = False) -> dict:
    """The changes offered from the pool (changed: id(route) -> metres off the original). The bigger change ("preferred") is
    the best fitting route, however much of the original it leaves. The small change ("efficient") keeps at least REFINE_KEEP
    of the original and fits worse than the bigger one: of those, the one leaving the original least among the ones that gain
    at least REFINE_SMALL_SHARE of what the best of them gains and leave REFINE_SMALL_CHANGE of the original (if any do). With no small change the one option is "balanced"."""
    if not pool:
        return {}
    best = lambda routes: max(routes, key=lambda c: (round(c.match, 6), -c.length_m))      # noqa: E731
    bigger = best(pool)
    near = [c for c in pool if changed[id(c)] < changed[id(bigger)] and c.match < bigger.match - MIN_GAIN
            and c.length_m - changed[id(c)] >= REFINE_KEEP * original.length_m]
    if near and not shorter:
        gain = best(near).match - original.match
        near = [c for c in near if c.match - original.match >= REFINE_SMALL_SHARE * gain]
        near = [c for c in near if changed[id(c)] >= REFINE_SMALL_CHANGE * original.length_m] or near
    if not near:
        return {"balanced": bigger}
    return {"efficient": min(near, key=lambda c: (changed[id(c)], -c.match)), "preferred": bigger}


def _search_loops(graph: Graph, prep: Prepared, edge_mis: np.ndarray, shortest: Candidate, mismatch: np.ndarray, intensity: float) -> SearchResult:
    """A loop from a length: the loops of every heading at s = 0 and, with a preference, at a few higher s. The options are the
    best fitting ones that are about the right length, do not run close to themselves and are round enough, each from a
    different part of the area (distinct as routes), so the three differ by direction. The base route is not among them."""
    shortest.close, shortest.roundness = prep.base_shape
    found = {tuple(shortest.edges): shortest}
    for anchors, (path, _, (close, roundness)) in prep.zero.items():
        if tuple(path[1]) not in found:
            found[tuple(path[1])] = _candidate(graph, path, edge_mis, 0.0)
            found[tuple(path[1])].close, found[tuple(path[1])].roundness = close, roundness
        found[tuple(path[1])].anchors = anchors
    shortest.anchors = prep.anchors
    if intensity > 0:
        headings = [a for a, (path, _, (close, roundness)) in prep.zero.items()
                    if loop_ok(found[tuple(path[1])], prep.loop_m)] or list(prep.zero)
        for anchors in headings:
            pricer = prep.pricer.for_anchors(anchors)
            for s in LOOP_SENSITIVITIES:
                made = loops.ride_path(prep.network, graph, graph.length * (1 + s * edge_mis), anchors, pricer)
                if made is None or tuple(made[0][1]) in found:
                    continue
                c = _candidate(graph, made[0], edge_mis, s)
                c.close, c.roundness = loops.shape(graph, pricer, made[1], made[0][0])
                c.anchors = anchors
                found[tuple(made[0][1])] = c
    chosen: list[Candidate] = []
    if PLACE_LOOPS:
        # Loops through the places that fit as well; every loop without its spurs and tails, then picked (_choose_loops)
        made = _place_loops(graph, prep.s, prep.allowed, edge_mis, prep.loop_m) if intensity > 0 else []
        roads = place_loops.Roads(graph, prep.allowed)
        trimmed = {}
        for c in [*found.values(), *made]:
            if c is not shortest:
                edges, nodes, _ = place_loops.trim(c.edges, c.nodes, [0] * len(c.edges))
                trimmed.setdefault(tuple(edges), c)
        pool = [_cleaned(graph, roads, c, edge_mis) for c in trimmed.values()]
        chosen = _choose_loops(graph, shortest, pool, prep.loop_m)
        candidates = list({tuple(c.edges): c for c in [*found.values(), *made, *pool]}.values())
        options = _name(chosen)
        improved = any(c.match > shortest.match + MIN_GAIN for c in chosen)
        return SearchResult(shortest, options, recommend(intensity, list(options)), intensity, mismatch, candidates, improved)
    for strict in (True, False):
        pool = sorted((c for c in found.values() if c is not shortest and loop_ok(c, prep.loop_m, strict)),
                      key=lambda c: (-round(c.match, 3), -(c.roundness or 0.0)))
        for c in pool:
            if len(chosen) < WANTED_OPTIONS and all(c is not o for o in chosen) and _distinct(graph, c, [shortest, *chosen]):
                chosen.append(c)
    options = _name(chosen)
    improved = any(c.match > shortest.match + MIN_GAIN for c in chosen)
    return SearchResult(shortest, options, recommend(intensity, list(options)), intensity, mismatch, list(found.values()), improved)


SPOTS_MAX = 8                       # places offered along a route for a street photo (the app shows the best three that have one)
SPOT_GAP_MIN_M, SPOT_GAP_MAX_M = 200.0, 600.0     # two places are at least route length / 6 apart, within these limits
SPOT_MAX_MISMATCH = 0.5             # a stretch that fits worse than this (or is unscored: MISSING_MISMATCH) is not a place to show


def spots(graph: Graph, edges: list[int], edge_mis: np.ndarray, k: int = SPOTS_MAX) -> list[tuple[float, float, float, float]]:
    """The places along a route that fit the preference best: [(lon, lat, match, metres from the start)], best first, at most k.

    A place is the middle of a road of the route. The roads that fit best come first; one is skipped when it is too near
    (along the route, or as the crow flies) to a place already chosen, so the places are spread over the ride."""
    if not len(edges):
        return []
    edges = np.asarray(edges)
    length = graph.length[edges]
    total = float(length.sum())
    along = np.cumsum(length) - length / 2
    mis = edge_mis[edges]
    gap = float(np.clip(total / 6, SPOT_GAP_MIN_M, SPOT_GAP_MAX_M))
    lon = (graph.lon[graph.u[edges]] + graph.lon[graph.v[edges]]) / 2
    lat = (graph.lat[graph.u[edges]] + graph.lat[graph.v[edges]]) / 2
    x, y = lon * graph.kx, lat * graph.ky
    chosen: list[int] = []
    for i in np.lexsort((-length, mis)):                        # lowest mismatch first, the longer road first among equals
        if not mis[i] < SPOT_MAX_MISMATCH:                      # also false for NaN
            break
        if all(abs(along[i] - along[j]) >= gap and np.hypot(x[i] - x[j], y[i] - y[j]) >= gap / 2 for j in chosen):
            chosen.append(int(i))
            if len(chosen) == k:
                break
    return [(float(lon[i]), float(lat[i]), float(1 - mis[i]), float(along[i])) for i in chosen]


def profile(graph: Graph, cells: np.ndarray, X: np.ndarray, edges: list[int], dims: list[int]) -> dict[int, float]:
    """Length-weighted mean predicted score along a route for the given dimensions (dimension index -> value).

    cells/X are Prepared.cells and the scores; unscored cells are ignored; a dimension with no score is left out."""
    full = np.full((len(graph.cell_list), X.shape[1]), np.nan)
    full[cells] = X
    total, weight = np.zeros(len(dims)), np.zeros(len(dims))
    for k in edges:
        rows = full[graph.flat[graph.ptr[k]:graph.ptr[k + 1]]][:, dims]
        ok = ~np.isnan(rows).all(axis=0)
        total[ok] += graph.length[k] * np.nanmean(rows[:, ok], axis=0)
        weight[ok] += graph.length[k]
    return {d: float(total[i] / weight[i]) for i, d in enumerate(dims) if weight[i] > 0}
