"""Loops through places: find the places that fit the preference first, then decide the shape.

The polygon loops of loops.py fix the shape first (a polygon in each of loops.HEADINGS directions) and then look for good roads
near it; when the good roads lie elsewhere, or water or a barrier is in the way, none of them fits. Here:

  1. places   up to N_PLACES nodes on stretches of good road (attractors.stretches), spread out, that a loop of the length
              asked for can reach (the ride out and back through the node between REACH of the length)
  2. legs     the cheapest leg between every two of them and the start, at sensitivity LEG_S (good roads where they are
              cheap): one Dijkstra per place
  3. order    every visit of 1 to 3 places whose legs add up to LENGTH of the length, ranked by how well its roads fit, less
              the share ridden twice and the length error; the best REFINE that do not share most of their roads
  4. route    each of those again as a ride through its places (loops.ride_path: legs avoid the roads already used)

Without a preference (every mismatch the same) the places are spread over the area instead (farthest first): a loop of about
the right length where no polygon fits (route_search.prepare_loop).

A ride often goes up a road and comes back the same way, or beside it (a tail): trim() cuts a road ridden and at once ridden
back, untail() a part of the ride that leaves a place, mostly runs beside itself and comes back to that place, when a short
road joins its ends. tail_m() measures the longest tail left; route_search picks the loops with it (TAIL_WEIGHT).

Measured on 66 starts in greater Boston (6, 10, 15 and 25 km, four preferences, 1028 rides): the best loop offered fits the
preference better than the polygon loops alone, loops exist for the 35 % of 6 km starts where no polygon loop has the length,
and 1-2 % of the best loops keep a tail longer than 600 m. It takes about 1.7 times the time of the polygon loops alone."""
import heapq

import numpy as np
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from api import attractors, loops, road_graph
from api.road_graph import Graph

N_PLACES = 12            # places the loops go through
REACH = (0.15, 0.9)      # a place's ride out and back, as a share of the loop length
MIN_SPREAD_M = 500.0     # two places are at least this far apart, or loop length / SPREAD_SHARE when that is more
SPREAD_SHARE = 18.0
LEG_S = 4.0              # sensitivity of the legs between places
LENGTH = (0.75, 1.12)    # a visit's legs add up to this share of the loop length
LENGTH_WEIGHT = 0.1      # rank lost per unit of length error
SAME_ROADS = 0.75        # two visits sharing this share of their roads are the same loop
REFINE = 8               # visits routed again as rides

MIN_ROUNDNESS = 0.10     # a loop offered is at least this round (loops.MIN_ROUNDNESS is for polygon loops)
MAX_DOUBLED = 0.15       # ... and at most this share of it runs beside another part of it (doubled())
MAX_TAIL_M = 300.0       # a tail up to this long costs nothing ...
TAIL_WEIGHT = 0.2        # ... a longer one this much match per kilometre beyond it

STEP_M = 15.0            # untail: spacing of the points a ride is compared with itself at
BESIDE_M = 40.0          # two points of a ride this close (and not neighbours along it) are the same way twice
CLOSE_CUT_M = 80.0       # a tail begins and ends at places at most this far apart
CONNECT_M = 100.0        # the road that joins them after the cut is at most this long
TAIL_SHARE = 0.5         # share of the cut part that must run beside itself
MAX_TAIL = 0.35          # of the ride: no longer part is cut
MIN_PART_M = 60.0        # a part shorter than this along the ride is not a tail


def places(graph: Graph, s: int, allowed: np.ndarray, edge_mis: np.ndarray, reach: np.ndarray, loop_m: float) -> list[int]:
    """Up to N_PLACES nodes for loops of loop_m from s; reach: the shortest ride s -> node -> s for every node."""
    spread = max(MIN_SPREAD_M, loop_m / SPREAD_SHARE)
    xy = np.c_[graph.lon * graph.kx, graph.lat * graph.ky]
    lo, hi = REACH[0] * loop_m, REACH[1] * loop_m
    values = edge_mis[allowed]
    if not len(values) or np.ptp(values) == 0:          # no preference: spread over the area, farthest first
        nodes = np.unique(np.r_[graph.u[allowed], graph.v[allowed]])
        nodes = nodes[(reach[nodes] >= lo) & (reach[nodes] <= hi)]
        chosen, gap = [], np.full(len(nodes), np.inf)
        if not len(nodes):
            return []
        nxt = int(np.argmax(reach[nodes]))
        while len(chosen) < N_PLACES and gap[nxt] >= spread:
            chosen.append(int(nodes[nxt]))
            gap = np.minimum(gap, np.hypot(*(xy[nodes] - xy[nodes[nxt]]).T))
            nxt = int(np.argmax(gap))
        return chosen
    chosen: list[int] = []
    parts = attractors.stretches(graph, attractors.good_edges(edge_mis, allowed))
    for round_ in range(4):                       # one place per stretch first, the long stretches get more later
        for _, nodes in parts:
            if len(chosen) >= N_PLACES:
                return chosen
            ok = nodes[(reach[nodes] <= hi) & (reach[nodes] >= lo)]
            if chosen and len(ok):
                d = np.min(np.hypot(xy[ok, None, 0] - xy[chosen, 0][None, :], xy[ok, None, 1] - xy[chosen, 1][None, :]), axis=1)
                ok = ok[d >= spread]
            if len(ok):
                chosen.append(int(ok[np.argmax(reach[ok])] if round_ == 0 else ok[len(ok) // 2]))
    return chosen


def through_places(graph: Graph, s: int, allowed: np.ndarray, edge_mis: np.ndarray, loop_m: float):
    """Loops of about loop_m from s through good places: [(nodes, edges, anchors, (close, roundness))], spurs trimmed."""
    lengths = road_graph.Through(graph, graph.length, s, s, allowed)
    pts = places(graph, s, allowed, edge_mis, lengths.from_s + lengths.to_t, loop_m)
    if not pts:
        return []
    cost = graph.length * (1 + LEG_S * edge_mis)
    direction = road_graph.one_way(graph)
    matrix, keys, kept = road_graph._matrix(graph.n, graph.u[allowed], graph.v[allowed], cost[allowed], allowed,
                                            None if direction is None else direction[allowed])
    directed = keys is None
    if directed:                                  # one key per arc, ascending as the matrix is laid out
        keys = np.repeat(np.arange(graph.n, dtype=np.int64), np.diff(matrix.indptr)) * graph.n + matrix.indices
    stops = [s, *pts]
    _, pred = dijkstra(matrix, directed=directed, indices=stops, return_predecessors=True)     # one row per stop
    legs = {}                                     # (i, j) -> (length, mismatch metres, edge set)
    for i, a in enumerate(stops):
        for j, b in enumerate(stops):
            if i == j or pred[i, b] < 0:
                continue
            path = [b]
            while path[-1] != a:
                path.append(int(pred[i, path[-1]]))
            path.reverse()
            p, q = np.array(path[:-1], np.int64), np.array(path[1:], np.int64)
            if not directed:
                p, q = np.minimum(p, q), np.maximum(p, q)
            edges = kept[np.searchsorted(keys, p * graph.n + q)]
            w = graph.length[edges]
            legs[i, j] = (float(w.sum()), float((w * edge_mis[edges]).sum()), set(edges.tolist()))
    n = len(stops)
    visits = [(a,) for a in range(1, n)] + [(a, b) for a in range(1, n) for b in range(1, n) if a != b]
    visits += [(a, b, c) for a in range(1, n) for b in range(1, n) for c in range(1, n) if len({a, b, c}) == 3]
    ranked = []
    for visit in visits:
        hops = list(zip((0, *visit), (*visit, 0)))
        if any(h not in legs for h in hops):
            continue
        total = sum(legs[h][0] for h in hops)
        if not LENGTH[0] * loop_m <= total <= LENGTH[1] * loop_m:
            continue
        union = set().union(*(legs[h][2] for h in hops))
        twice = 1 - float(graph.length[list(union)].sum()) / total
        match = 1 - sum(legs[h][1] for h in hops) / total
        ranked.append((match - twice - LENGTH_WEIGHT * abs(total / loop_m - 1), visit, union))
    ranked.sort(key=lambda x: -x[0])
    picked = []
    for _, visit, union in ranked:                # the best ones that are not nearly the same roads
        if all(len(union & other) < SAME_ROADS * min(len(union), len(other)) for _, other in picked):
            picked.append((visit, union))
            if len(picked) == REFINE:
                break
    network = road_graph.Network(graph, allowed, keep=sorted(set(stops)))
    pricer = loops.Pricer(graph, allowed)
    out = []
    for visit, _ in picked:
        anchors = (s, *(stops[i] for i in visit), s)
        priced = pricer.for_anchors(anchors)
        made = loops.ride_path(network, graph, cost, anchors, priced)
        if made is None:
            continue
        (nodes, edges), parts = made
        leg_of = [k for k, leg in enumerate(parts) for _ in leg]
        edges, nodes, leg_of = trim(edges, nodes, leg_of)
        if not edges:
            continue
        parts = [[e for e, leg in zip(edges, leg_of) if leg == k] for k in range(len(anchors) - 1)]
        out.append((nodes, edges, anchors, loops.shape(graph, priced, parts, nodes)))
    return out


def trim(edges, nodes, leg_of):
    """Cut the spurs: a road ridden and at once ridden back. (edges, nodes, leg_of) without them."""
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


class Roads:
    """The arcs a bike may ride, for the very short searches that join the ends of a cut (a plain Dijkstra that stops at
    `limit` metres)."""

    def __init__(self, graph: Graph, allowed: np.ndarray):
        direction = road_graph.one_way(graph)
        d = np.zeros(len(allowed), np.int8) if direction is None else direction[allowed]
        u, v = graph.u[allowed], graph.v[allowed]
        src = np.r_[u[d >= 0], v[d <= 0]]
        order = np.argsort(src, kind="stable")
        self.dst = np.r_[v[d >= 0], u[d <= 0]][order]
        self.edge = np.r_[allowed[d >= 0], allowed[d <= 0]][order]
        self.ptr = np.searchsorted(src[order], np.arange(graph.n + 1))
        self.length = graph.length

    def path(self, a: int, b: int, limit: float):
        """(length, nodes, edges) from a to b, or None when there is none of at most `limit` metres."""
        best, heap = {a: 0.0}, [(0.0, a, [a], [])]
        while heap:
            d, x, nodes, edges = heapq.heappop(heap)
            if x == b:
                return d, nodes, edges
            if d > best[x]:
                continue
            for k in range(self.ptr[x], self.ptr[x + 1]):
                y, e = int(self.dst[k]), int(self.edge[k])
                nd = d + float(self.length[e])
                if nd <= limit and nd < best.get(y, np.inf):
                    best[y] = nd
                    heapq.heappush(heap, (nd, y, nodes + [y], edges + [e]))
        return None


def untail(graph: Graph, roads: Roads, nodes, edges):
    """Cut the tails: a part of the ride that leaves a place, mostly runs beside itself (back the same way, on the road next
    to it, over the other side of a bridge, or round a small block and back) and returns to that place, when the two ends
    are one junction or a short road (CONNECT_M) joins them. (nodes, edges); the start and the end stay."""
    for _ in range(4):                                       # a cut can reveal another one
        xy = np.array(graph.route_coords(nodes, edges)) * [graph.kx, graph.ky]
        along = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
        total = along[-1]
        node_at = np.r_[0, np.cumsum([len(graph.coords[k]) // 2 - 1 for k in edges])].astype(int)
        a_node, p_node = along[node_at], xy[node_at]
        at = np.arange(0, total, STEP_M)
        pts = np.c_[np.interp(at, along, xy[:, 0]), np.interp(at, along, xy[:, 1])]
        pairs = cKDTree(pts).query_pairs(BESIDE_M, output_type="ndarray")
        pairs = pairs[(pairs[:, 1] - pairs[:, 0]) * STEP_M >= MIN_PART_M]
        nxt, prv = np.full(len(at), len(at) + 1), np.full(len(at), -1)       # per point: the next and the last point beside it
        np.minimum.at(nxt, pairs[:, 0], pairs[:, 1])
        np.maximum.at(prv, pairs[:, 1], pairs[:, 0])
        ij = cKDTree(p_node).query_pairs(CLOSE_CUT_M, output_type="ndarray")
        size = a_node[ij[:, 1]] - a_node[ij[:, 0]]
        ij = ij[(size >= MIN_PART_M) & (size <= MAX_TAIL * total)]
        far, near = {}, {}                                   # per node: the farthest closure after and before it
        for i, j in ij.tolist():
            far[i] = max(far.get(i, 0), j)
            near[j] = min(near.get(j, i), i)
        node_arr = np.asarray(nodes)
        wanted = set(far.items()) | {(i, j) for j, i in near.items()} | {(i, j) for i, j in ij.tolist() if node_arr[i] == node_arr[j]}
        # the share of each part that runs beside itself, all parts at once
        ij = np.array(sorted(wanted), np.int64).reshape(-1, 2)
        lo = np.ceil(a_node[ij[:, 0]] / STEP_M).astype(np.int64)
        hi = np.minimum(len(at) - 1, (a_node[ij[:, 1]] // STEP_M).astype(np.int64))
        any_before = np.r_[0, np.cumsum((nxt <= len(at)) | (prv >= 0))]      # points with a neighbour anywhere in the ride
        may = hi > lo
        may[may] = any_before[hi[may] + 1] - any_before[lo[may]] >= TAIL_SHARE * (hi[may] - lo[may] + 1)
        ij, lo, hi = ij[may], lo[may], hi[may]
        count = hi - lo + 1
        part = np.repeat(np.arange(len(ij)), count)
        sample = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(lo, count)
        beside = (nxt[sample] <= hi[part]) | (prv[sample] >= lo[part])
        share = np.bincount(part, beside, len(ij)) / np.maximum(count, 1)
        ok = share >= TAIL_SHARE
        gain = (share - 0.35) * (a_node[ij[:, 1]] - a_node[ij[:, 0]])
        cuts = []
        for _, i, j in sorted(zip(gain[ok].tolist(), ij[ok, 0].tolist(), ij[ok, 1].tolist()), reverse=True):
            if any(i < jj and ii < j for ii, jj, _, _ in cuts):
                continue
            if nodes[i] == nodes[j]:
                cuts.append((i, j, None, []))                # one junction: nothing joins the ends
                continue
            link = roads.path(int(nodes[i]), int(nodes[j]), CONNECT_M)
            if link and link[0] <= a_node[j] - a_node[i] - MIN_PART_M:
                cuts.append((i, j, link[1][1:-1], link[2]))
        if not cuts:
            break
        nodes, edges = list(nodes), list(edges)
        for i, j, mid, link in sorted(cuts, reverse=True):
            if mid is None:
                nodes[i + 1:j + 1] = []
            else:
                nodes[i + 1:j] = mid
            edges[i:j] = link
        if not edges:
            break
    return nodes, edges


def _beside(graph: Graph, nodes, edges, gap_m: float):
    """Points 20 m apart along the ride, and which of them have another part of the ride within 40 m that is more than gap_m
    away along it (either way round the loop) and lie more than 300 m from the start."""
    xy = np.array(graph.route_coords(nodes, edges)) * [graph.kx, graph.ky]
    along = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    total = along[-1]
    at = np.arange(0, total, 20.0)
    pts = np.c_[np.interp(at, along, xy[:, 0]), np.interp(at, along, xy[:, 1])]
    pairs = cKDTree(pts).query_pairs(40.0, output_type="ndarray")
    gap = np.abs(at[pairs[:, 0]] - at[pairs[:, 1]])
    hit = np.zeros(len(at), bool)
    hit[pairs[np.minimum(gap, total - gap) > gap_m].ravel()] = True
    away = np.hypot(*(pts - pts[0]).T) > 300.0
    return hit, away


def doubled(graph: Graph, nodes, edges) -> float:
    """Share of the ride (more than 300 m from the start) that has another part of the ride within 40 m: the way out again, on
    the same road or the one beside it. loops.shape only compares different legs, so it misses this inside a leg."""
    hit, away = _beside(graph, nodes, edges, 150.0)
    return float(hit[away].mean()) if away.any() else 0.0


def tail_m(graph: Graph, nodes, edges) -> float:
    """Metres of the longest unbroken stretch (away from the start) that has another part of the ride within 40 m: what one
    sees as a tail on the map. Gaps of up to 100 m (the tip of a spur) do not break it."""
    hit, away = _beside(graph, nodes, edges, 80.0)
    best = run = miss = 0
    for h in hit & away:
        if h:
            run += 1 + (miss if run else 0)
            miss = 0
        else:
            miss += 1
            if miss > 5:
                run = 0
        best = max(best, run)
    return 20.0 * best


def tail_cost(graph: Graph, nodes, edges) -> float:
    """The match a loop loses for its longest tail."""
    return TAIL_WEIGHT * max(0.0, tail_m(graph, nodes, edges) - MAX_TAIL_M) / 1000
