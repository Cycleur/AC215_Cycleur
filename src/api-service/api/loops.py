"""Rides through waypoints, and loops from one point and a length. Nothing here depends on route_search.
Each leg is a cheapest route where roads used by earlier legs cost more, as in GraphHopper's round_trip, so a loop does not
come back the way it went. Roads near those legs cost more too, since a way back one street over is the same scenery.
"""
import math

import numpy as np
from scipy.spatial import cKDTree

from api import road_graph
from api.road_graph import Graph, NoRouteError

MAX_VIA = 3                  # points a rider may add between the start and the end
CIRCUITY = 1.3               # road length / straight length of a loop's polygon (measured on the benchmark routes)
HEADINGS = 8                 # directions tried for a loop from a length
LOOP_VIA = 3                 # via points of such a loop; with the start, the corners of a square
LOOP_TOLERANCE = 0.15        # a loop may be this much shorter or longer than the length asked for
MIN_LOOP_M, MAX_LOOP_M = 3000.0, 60000.0
LEG_FACTOR = 8.0             # a road an earlier leg used costs this much more; falls off linearly to 1 at LEG_REACH_M
LEG_REACH_M = 400.0
FREE_ZONE_M = 300.0          # legs meet near the ride's points, so nothing is penalised or measured there
CLOSE_M = 150.0              # a road this close to another leg counts as doubling back, see shape()
MAX_CLOSE = 0.10             # an offered loop doubles back on less than this share of its length
MIN_ROUNDNESS = 0.25         # and is at least this round: circle 1, square 0.79, out-and-back 0
BASE_BOUND = 1.4             # tiles of a ride through points cover a base route up to this much longer than its plain legs


def polygon_radius(loop_m: float) -> float:
    """Radius (metres) of the regular polygon, start and LOOP_VIA corners, whose perimeter is about a loop of this length."""
    sides = LOOP_VIA + 1
    return loop_m / CIRCUITY / sides / (2 * math.sin(math.pi / sides))


def search_radius(loop_m: float) -> float:
    """How far from the start a loop of this length may wander: the area read and scored for it."""
    return 2.4 * polygon_radius(loop_m) + 1500.0


def snap_all(graph: Graph, points, names=None) -> list[int]:
    """The nearest node to each (lon, lat). NoRouteError(too_far_from_road) when one is farther than COVERAGE_MARGIN_M."""
    nodes = []
    for i, (lon, lat) in enumerate(points):
        node, metres = graph.snap(lon, lat)
        if metres > road_graph.COVERAGE_MARGIN_M:
            which = names[i] if names else ("start" if i == 0 else "end" if i == len(points) - 1 else "via")
            raise NoRouteError(f"The {which} is {metres:,.0f} m from the nearest road we route on. Choose a spot closer to a road.",
                               "too_far_from_road", which=which, distance_m=round(metres), index=i,
                               nearest=[round(float(graph.lon[node]), 6), round(float(graph.lat[node]), 6)])
        nodes.append(node)
    return nodes


class Pricer:
    """Prices the roads near the legs a ride has made so far. Built once for the edges a ride may use; for_anchors() gives it
    the points where this ride's legs meet."""

    def __init__(self, graph: Graph, allowed, anchors=()):
        self.graph, self.allowed = graph, np.asarray(allowed, dtype=np.int64)
        u, v = graph.u[self.allowed], graph.v[self.allowed]
        self.mid = np.c_[(graph.lon[u] + graph.lon[v]) / 2 * graph.kx, (graph.lat[u] + graph.lat[v]) / 2 * graph.ky]
        self.tree = cKDTree(self.mid)
        self.where = np.full(graph.m, -1, dtype=np.int64)               # edge -> its row in mid (-1: not allowed)
        self.where[self.allowed] = np.arange(len(self.allowed))
        self.free = np.zeros(len(self.allowed), bool)
        if len(anchors):
            self.free = self._free(anchors)

    def _free(self, anchors) -> np.ndarray:
        a = list(dict.fromkeys(int(x) for x in anchors))
        xy = np.c_[self.graph.lon[a] * self.graph.kx, self.graph.lat[a] * self.graph.ky]
        free = np.zeros(len(self.allowed), bool)
        for rows in self.tree.query_ball_point(xy, FREE_ZONE_M):
            free[rows] = True
        return free

    def for_anchors(self, anchors) -> "Pricer":
        other = object.__new__(Pricer)
        other.__dict__.update(self.__dict__)
        other.free = self._free(anchors)
        return other

    def rows(self, edges) -> np.ndarray:
        rows = self.where[np.asarray(edges, dtype=np.int64)]
        return np.unique(rows[rows >= 0])

    def factor(self, used_edges) -> np.ndarray:
        """Cost factor per edge for the next leg: LEG_FACTOR on roads the earlier legs used, falling linearly to 1 at
        LEG_REACH_M. Edges within FREE_ZONE_M of the ride's points stay at 1."""
        out = np.ones(self.graph.m)
        rows = self.rows(used_edges)
        if not len(rows):
            return out
        points = self.mid[rows]
        lo, hi = points.min(axis=0) - LEG_REACH_M, points.max(axis=0) + LEG_REACH_M
        box = np.flatnonzero((self.mid[:, 0] >= lo[0]) & (self.mid[:, 0] <= hi[0]) & (self.mid[:, 1] >= lo[1]) & (self.mid[:, 1] <= hi[1]))
        d = cKDTree(points).query(self.mid[box], distance_upper_bound=LEG_REACH_M)[0]      # inf: no used road within reach
        hit = np.isfinite(d)
        near, d = box[hit], d[hit]
        f = 1 + (LEG_FACTOR - 1) * np.clip(1 - d / LEG_REACH_M, 0, 1)
        f[self.free[near]] = 1.0
        out[self.allowed[near]] = f
        return out


def ride_path(network, graph: Graph, cost: np.ndarray, anchors, pricer: Pricer, stops: bool = True):
    """The ride through the anchor nodes in order: ((nodes, edges), legs) or None when a leg has no route. Every leg is the
    cheapest route over `cost` times the penalty for the roads the earlier legs used. network.path(cost, a, b) finds a leg.

    A rider who stops at an anchor may leave it in any direction. With stops=False, for corners that no one chose, the ride
    goes on through them. Where that only works by turning round, as in a dead end, the way in and out is cut; None when
    that leaves nothing or a turn that is not allowed."""
    nodes, edges, legs = [int(anchors[0])], [], []
    used = np.empty(0, dtype=np.int64)
    for a, b in zip(anchors[:-1], anchors[1:]):
        price = cost if not len(used) else cost * pricer.factor(used)
        path = network.path(price, int(a), int(b), after=edges[-1]) if edges and not stops else None
        path = path or network.path(price, int(a), int(b))
        if path is None:
            return None
        leg = [int(e) for e in path[1]]
        nodes += [int(x) for x in path[0][1:]]
        edges += leg
        legs.append(leg)
        used = np.concatenate([used, np.asarray(leg, dtype=np.int64)])
    if not stops:
        edges, nodes, leg_of = trim(edges, nodes, [k for k, leg in enumerate(legs) for _ in leg])
        if not edges or not road_graph.turns_allowed(graph, nodes, edges):
            return None
        legs = [[e for e, k in zip(edges, leg_of) if k == i] for i in range(len(legs))]
    return (nodes, edges), legs


def trim(edges, nodes, leg_of):
    """Cut spurs, where a road is ridden and at once ridden back. Returns (edges, nodes, leg_of) without them."""
    ke, kn, kl = [], [nodes[0]], []
    for e, node, leg in zip(edges, nodes[1:], leg_of):
        if ke and ke[-1] == e:
            ke.pop()
            kn.pop()
            kl.pop()
        else:
            ke.append(e)
            kn.append(node)
            kl.append(leg)
    return ke, kn, kl


def shape(graph: Graph, pricer: Pricer, legs, nodes) -> tuple[float, float | None]:
    """Share of the ride's length within CLOSE_M of another leg, free zones excluded, and the ride's roundness.
    Roundness is 4 pi A / P^2, 1 for a circle, for a ride that returns to its start; otherwise None."""
    close = total = 0.0
    rows = [pricer.where[np.asarray(leg, dtype=np.int64)] if leg else np.empty(0, dtype=np.int64) for leg in legs]
    for i, leg in enumerate(legs):
        others = np.concatenate([pricer.mid[r] for j, r in enumerate(rows) if j != i and len(r)] or [np.empty((0, 2))])
        if not leg or not len(others):
            continue
        mine = pricer.mid[rows[i]]
        w = graph.length[np.asarray(leg, dtype=np.int64)]
        outside = ~pricer.free[rows[i]]
        d = cKDTree(others).query(mine)[0]
        close += float(w[outside & (d < CLOSE_M)].sum())
        total += float(w[outside].sum())
    roundness = None
    if len(nodes) > 3 and nodes[0] == nodes[-1]:
        xy = np.c_[graph.lon[nodes] * graph.kx, graph.lat[nodes] * graph.ky]
        area = abs(0.5 * float(np.sum(xy[:-1, 0] * xy[1:, 1] - xy[1:, 0] * xy[:-1, 1])))
        length = float(sum(graph.length[leg].sum() for leg in legs if leg))
        roundness = 4 * math.pi * area / length ** 2 if length > 0 else None
    return (close / total if total > 0 else 0.0), roundness


def corners(graph: Graph, near_nodes: np.ndarray, tree: cKDTree, start: int, loop_m: float, heading: int) -> list[int] | None:
    """Via nodes of the loop heading in direction `heading` of HEADINGS: the corners of a regular polygon with the start
    as one corner, each moved to the nearest of near_nodes, whose KD-tree in metres is `tree`.
    None when two corners coincide, as for a start in a dead end."""
    r = polygon_radius(loop_m)
    sx, sy = graph.lon[start] * graph.kx, graph.lat[start] * graph.ky
    theta = 2 * math.pi * heading / HEADINGS
    cx, cy = sx + r * math.cos(theta), sy + r * math.sin(theta)
    a0 = math.atan2(sy - cy, sx - cx)
    sides = LOOP_VIA + 1
    vias = [int(near_nodes[tree.query([cx + r * math.cos(a0 + 2 * math.pi * k / sides), cy + r * math.sin(a0 + 2 * math.pi * k / sides)])[1]])
            for k in range(1, sides)]
    if len({start, *vias}) < sides:
        return None
    return vias
