"""Road graph for route planning: loading, nearest-node lookup, shortest paths and the detour ellipse.

The graph is built offline by src/region-builder (with src/routing-graph) and read from a state network's tiles
(api/network.py, which joins the tiles a ride needs into one Graph with from_tables).
It is undirected; every edge knows which H3 cells (resolution 10) it passes through. Street attributes (speed limit,
lighting, traffic lights, one-way, turn restrictions) are only reported about a route (conditions()), not used to find it.

Memory: per-edge lists (shape points, H3 cells) are kept as two numpy arrays each (Ragged) and every attribute as one
array, read straight from Parquet, so an edge costs tens of bytes instead of several Python objects (Boston's inner
region: about 160 MB instead of 600 MB).
"""
import math
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree


SAME_JUNCTION_M = 40     # signal nodes closer than this along a route belong to one junction
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone", "woodchips",
           "compacted"}


class UnknownGraphError(ValueError):
    pass


class NoRouteError(ValueError):
    """No route can be planned (the API answers 422). `code` says why, `info` gives the details:
      too_far_from_road  a point is farther than MAX_SNAP_M from any road; info: which ("start" or "end"), distance_m
      outside_coverage   a point is outside the area the road graph covers; info: which
      not_connected      no road joins the two points
    The message is a sentence the app can show as it is."""

    def __init__(self, message: str, code: str = "not_connected", **info):
        super().__init__(message)
        self.code, self.info = code, info


COVERAGE_MARGIN_M = 500.0    # a point this far outside the box of a graph's nodes cannot be within reach of a road (MAX_SNAP_M)


def snap_points(graph: "Graph", start: tuple[float, float], end: tuple[float, float]) -> tuple[int, float, int, float]:
    """The nearest nodes to start and end (lon, lat) and their distances in metres: (s, s_m, t, t_m).
    NoRouteError(too_far_from_road) if either is farther than COVERAGE_MARGIN_M from every road."""
    s, s_m = graph.snap(*start)
    t, t_m = graph.snap(*end)
    for which, metres in (("start", s_m), ("end", t_m)):
        if metres > COVERAGE_MARGIN_M:
            raise NoRouteError(f"The {which} is {metres:,.0f} m from the nearest road we route on. Choose a spot closer to a road.",
                               "too_far_from_road", which=which, distance_m=round(metres))
    return s, s_m, t, t_m


def metres_per_degree(lat: float) -> tuple[float, float]:
    # Flat-earth approximation, accurate enough inside one city.
    return 111320.0 * math.cos(math.radians(lat)), 110540.0


class Ragged:
    """Rows of different lengths in two arrays, without a Python object per row: row k is values[ptr[k]:ptr[k + 1]]."""

    def __init__(self, values: np.ndarray, ptr: np.ndarray):
        self.values, self.ptr = values, ptr

    @classmethod
    def from_lists(cls, rows, dtype) -> "Ragged":
        lengths = [len(row) for row in rows]
        values = np.fromiter((x for row in rows for x in row), dtype=dtype, count=sum(lengths))
        return cls(values, np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64))

    def __len__(self):
        return len(self.ptr) - 1

    def __getitem__(self, k):
        return self.values[self.ptr[k]:self.ptr[k + 1]]

    def __setitem__(self, k, row):
        """Replace row k by a row of the same length."""
        if len(row) != self.ptr[k + 1] - self.ptr[k]:
            raise ValueError("a row can only be replaced by one of the same length")
        self.values[self.ptr[k]:self.ptr[k + 1]] = row


def _column(values):
    """One attribute column as arrays: numbers as numpy (NaN = unknown); text as (codes, values), code -1 = unknown."""
    if isinstance(values, (tuple, np.ndarray)):          # already in this form
        return values
    a = values if isinstance(values, (pa.Array, pa.ChunkedArray)) else pa.array(list(values))
    if isinstance(a, pa.ChunkedArray):
        a = a.combine_chunks()
    if pa.types.is_string(a.type) or pa.types.is_large_string(a.type):
        encoded = pc.dictionary_encode(a)
        codes = pc.fill_null(encoded.indices, -1).to_numpy().astype(np.int32)
        return codes, np.array(encoded.dictionary.to_pylist() + [None], dtype=object)    # code -1 takes the last: None
    if pa.types.is_integer(a.type) and a.null_count == 0:
        return a.to_numpy()
    return pc.cast(a, pa.float64()).to_numpy(zero_copy_only=False)


def _pick(column, edges) -> list:
    """A column's values for these edges, None where unknown."""
    if isinstance(column, tuple):
        codes, values = column
        return values[codes[edges]].tolist()
    return [None if x != x else x for x in column[edges].tolist()]        # x != x: NaN


@dataclass
class Graph:
    lon: np.ndarray        # node coordinates
    lat: np.ndarray
    u: np.ndarray          # edge endpoints (node numbers)
    v: np.ndarray
    length: np.ndarray     # edge length in metres
    cells: list | Ragged   # per edge: H3 cells it passes through, in travel order (as Ragged: indexes into cell_list)
    coords: list | Ragged  # per edge: flat [lon, lat, lon, lat, ...] from u to v
    attributes: dict | None = None    # per edge columns (way_id, maxspeed_mph, lit, surface, bike, oneway); None in old files
    signal: np.ndarray | None = None  # per node: traffic lights there
    restrictions: tuple = ()          # (from_way, via node, to_way, "no" | "only")
    cell_list: list | None = None     # the H3 cells that Ragged cells refer to (made here when cells are lists)
    ref_lat: float | None = None      # latitude of the metres-per-degree scale (default: the nodes' mean). The tiles of a
                                      # network share one, so a part of it measures distances exactly like the whole

    def __post_init__(self):
        if not isinstance(self.cells, Ragged):      # lists of H3 cells, as in the small graphs that tests make by hand
            self.cell_list = sorted({c for cs in self.cells for c in cs})
            index = {c: i for i, c in enumerate(self.cell_list)}
            self.cells = Ragged.from_lists([[index[c] for c in cs] for cs in self.cells], np.int64)
        if not isinstance(self.coords, Ragged):
            self.coords = Ragged.from_lists(self.coords, float)
        if self.attributes is not None:
            self.attributes = {name: _column(column) for name, column in self.attributes.items()}
        self.n, self.m = len(self.lon), len(self.u)
        # All (edge, cell) pairs stored edge by edge; ptr[k]:ptr[k+1] is the slice of edge k.
        self.flat, self.ptr = self.cells.values, self.cells.ptr
        self.kx, self.ky = metres_per_degree(float(np.mean(self.lat)) if self.ref_lat is None else self.ref_lat)
        self.west, self.south, self.east, self.north = (float(f(a)) for f, a in
                                                        ((np.min, self.lon), (np.min, self.lat), (np.max, self.lon), (np.max, self.lat)))
        self.tree = cKDTree(np.c_[self.lon * self.kx, self.lat * self.ky])

    def snap(self, lon: float, lat: float) -> tuple[int, float]:
        """Nearest node to a point, and its distance in metres."""
        dist, node = self.tree.query([lon * self.kx, lat * self.ky])
        return int(node), float(dist)

    def edge_cells(self, edge_ids) -> np.ndarray:
        """Sorted unique indexes (into cell_list) of the cells under the given edges."""
        edge_ids = np.asarray(edge_ids, dtype=np.int64)
        if not len(edge_ids):
            return np.empty(0, dtype=np.int64)
        size = self.ptr[edge_ids + 1] - self.ptr[edge_ids]
        flat = np.repeat(self.ptr[edge_ids] - np.r_[0, np.cumsum(size)[:-1]], size) + np.arange(int(size.sum()))
        return np.unique(self.flat[flat])

    def route_coords(self, nodes: list[int], edges: list[int]) -> list[list[float]]:
        """Polyline [[lon, lat], ...] of a route given as nodes and edge numbers."""
        out = []
        for node, k in zip(nodes, edges):
            flat = self.coords[k]
            points = list(zip(flat[0::2], flat[1::2]))
            if self.u[k] != node:
                points.reverse()
            out.extend(points if not out else points[1:])
        return [[float(x), float(y)] for x, y in out]

    def conditions(self, nodes: list[int], edges: list[int]) -> dict | None:
        """What OpenStreetMap says about the streets of a route given as nodes and edge numbers. Shares are of the length.
        A missing tag counts as unknown, never as "no"."""
        if self.attributes is None or not edges:
            return None
        a, length = self.attributes, self.length[edges]
        total = float(length.sum()) or 1.0
        share = lambda mask: round(float(length[np.array(mask, bool)].sum()) / total, 3)
        pick = lambda name: _pick(a[name], edges)
        speed, lit, surface, bike, way = (pick(n) for n in ("maxspeed_mph", "lit", "surface", "bike", "way_id"))
        known = [s for s in speed if s is not None]
        # a bike going against a one-way street: u -> v is the way's own direction
        against = [d == (-1 if self.u[k] == node else 1) for node, k, d in zip(nodes, edges, pick("oneway"))]
        lights, along, last = 0, 0.0, -1e9
        for node, step in zip(nodes, [0.0, *length]):
            along += float(step)
            if self.signal is not None and self.signal[node]:
                if along - last > SAME_JUNCTION_M:        # several signal nodes at one junction count once
                    lights += 1
                last = along
        banned = {(f, v, t) for f, v, t, kind in self.restrictions if kind == "no" and f != t}
        only = {}
        for f, v, t, kind in self.restrictions:
            if kind == "only":
                only.setdefault((f, v), set()).add(t)
        turns = sum((first, node, then) in banned or then not in only.get((first, node), {then})
                    for first, then, node in zip(way, way[1:], nodes[1:]))
        return {
            "speed_limit_mapped": share([s is not None for s in speed]),
            "speed_limit_max_mph": max(known) if known else None,
            "over_25mph": share([s is not None and s > 25 for s in speed]),
            "lit": share([x == 1 for x in lit]),
            "unlit": share([x == 0 for x in lit]),
            "bike_path": share([b == "path" for b in bike]),
            "bike_lane": share([b == "lane" for b in bike]),
            "shared_lane": share([b == "shared" for b in bike]),
            "unpaved": share([s in UNPAVED for s in surface]),
            "surface_mapped": share([s is not None for s in surface]),
            "traffic_lights": lights,
            "against_one_way_m": round(float(length[np.array(against, bool)].sum())),
            "restricted_turns": int(turns),
        }


ATTRIBUTES = ("way_id", "maxspeed_mph", "lit", "surface", "bike", "oneway")


def _list_column(column) -> tuple[pa.Array, np.ndarray]:
    """A list column as its values one after the other, and where each row starts."""
    column = column.combine_chunks() if isinstance(column, pa.ChunkedArray) else column
    lengths = pc.fill_null(pc.list_value_length(column), 0).to_numpy()
    return column.flatten(), np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64)


def from_tables(nodes, edges, rules=None, ref_lat=None) -> Graph:
    """A graph from the region's graph/ tables (pyarrow Tables, or dicts of columns), read straight into arrays."""
    nodes, edges = (t if isinstance(t, pa.Table) else pa.table(t) for t in (nodes, edges))
    if rules is not None and not isinstance(rules, pa.Table):
        rules = pa.table(rules)
    points, point_ptr = _list_column(edges["coords"])
    names, cell_ptr = _list_column(edges["cells"])
    encoded = pc.dictionary_encode(names)
    found = encoded.dictionary.to_pylist()
    order = sorted(range(len(found)), key=found.__getitem__)          # cell_list is sorted, like Graph makes it
    rank = np.empty(len(found), np.int64)
    rank[order] = np.arange(len(found))
    return Graph(
        nodes["lon"].to_numpy().astype(float), nodes["lat"].to_numpy().astype(float),
        edges["u"].to_numpy().astype(np.int64), edges["v"].to_numpy().astype(np.int64), edges["length_m"].to_numpy().astype(float),
        Ragged(rank[encoded.indices.to_numpy()], cell_ptr), Ragged(points.to_numpy().astype(float), point_ptr),
        attributes={name: _column(edges[name]) for name in ATTRIBUTES} if all(n in edges.column_names for n in ATTRIBUTES) else None,
        signal=nodes["signal"].to_numpy().astype(bool) if "signal" in nodes.column_names else None,
        restrictions=tuple(zip(*(rules[c].to_pylist() for c in ("from_way", "via", "to_way", "kind")))) if rules is not None and rules.num_rows else (),
        cell_list=[found[i] for i in order], ref_lat=ref_lat)


# ---------- Shortest paths (scipy) ----------

def _matrix(n, u, v, cost, ids):
    """Undirected sparse matrix keeping only the cheapest of several parallel edges (the first one on a tie).

    Returns (matrix, keys, kept): kept are the ids of the edges that were kept, keys their node pairs as a * n + b (a < b),
    in ascending order, so the edge between two nodes is found with a binary search."""
    a, b = np.minimum(u, v), np.maximum(u, v)
    key = a.astype(np.int64) * n + b
    order = np.argsort(key, kind="stable")              # by node pair, in input order inside a pair
    sorted_key = key[order]
    first = np.r_[True, sorted_key[1:] != sorted_key[:-1]] if len(key) else np.zeros(0, dtype=bool)
    keep = order[first]
    if not first.all():                                 # parallel edges: the cheapest, the first one on a tie
        starts = np.flatnonzero(first)
        c = cost[order]
        group = np.cumsum(first) - 1
        lowest = c == np.minimum.reduceat(c, starts)[group]
        winners, at = np.unique(group[lowest], return_index=True)
        keep[winners] = order[np.flatnonzero(lowest)[at]]
    return csr_matrix((np.maximum(cost[keep], 1e-6), (a[keep], b[keep])), shape=(n, n)), key[keep], ids[keep]


def _lengths(graph: Graph):
    """_matrix of the edge lengths over the whole graph. Lengths never change, so it is built once per graph."""
    cached = graph.__dict__.get("_length_matrix")
    if cached is None:
        cached = graph._length_matrix = _matrix(graph.n, graph.u, graph.v, graph.length, np.arange(graph.m))
    return cached


def distances(graph: Graph, source: int, limit: float = np.inf) -> np.ndarray:
    """Length in metres from source to every node; inf beyond limit (the search stops there, which is much faster)."""
    matrix, *_ = _lengths(graph)
    return dijkstra(matrix, directed=False, indices=source, limit=limit)


def shortest_tree(graph: Graph, s: int, t: int):
    """(route from s to t by length as (nodes, edge numbers) or None, length in metres from s to every node): one
    Dijkstra for both. The route is the one shortest_path(graph, graph.length, s, t) gives."""
    matrix, keys, kept = _lengths(graph)
    dist, pred = dijkstra(matrix, directed=False, indices=s, return_predecessors=True)
    return _trace(graph, dist, pred, keys, kept, s, t), dist


def _trace(graph, dist, pred, keys, kept, s, t):
    if not np.isfinite(dist[t]):
        return None
    nodes = [t]
    while nodes[-1] != s:
        nodes.append(int(pred[nodes[-1]]))
    nodes.reverse()
    p, q = np.array(nodes[:-1], dtype=np.int64), np.array(nodes[1:], dtype=np.int64)
    return nodes, kept[np.searchsorted(keys, np.minimum(p, q) * graph.n + np.maximum(p, q))].tolist()


def shortest_path(graph: Graph, cost: np.ndarray, s: int, t: int, edge_ids=None):
    """Cheapest route using only edge_ids (default: all). Returns (nodes, edge numbers) or None."""
    if edge_ids is None and cost is graph.length:
        matrix, keys, kept = _lengths(graph)
    else:
        ids = np.arange(graph.m) if edge_ids is None else np.asarray(edge_ids)
        matrix, keys, kept = _matrix(graph.n, graph.u[ids], graph.v[ids], cost[ids], ids)
    dist, pred = dijkstra(matrix, directed=False, indices=s, return_predecessors=True)
    return _trace(graph, dist, pred, keys, kept, s, t)


class Network:
    """A fixed set of edges as an undirected graph that is built once and re-weighted for every cost vector. A search runs
    about 30 shortest paths over the same edges (the ellipse) with different costs; rebuilding the matrix each time took
    about as long as Dijkstra itself.

    Gives the same routes as shortest_path(graph, cost, s, t, edge_ids): of parallel edges (between the same two nodes) a
    path uses the cheapest, the first one in edge_ids order on a tie.

    Dijkstra runs on a smaller graph. Most nodes join exactly two roads (a bend, or where a street changes name); a route
    that enters such a node leaves it by the other road. So every chain of them becomes one edge between the nodes at its
    ends, costing the sum of its roads, and only those end nodes (and the kept ones, the start and the end of the ride)
    are left to Dijkstra. A route over a chain is the same route, road for road, as over the full graph."""

    def __init__(self, graph: Graph, edge_ids, keep=()):
        """keep: graph nodes that must stay (the start and the end of the routes asked for). path() with another start
        or end inside a chain builds a Network that keeps it."""
        self.graph = graph
        self.ids = np.asarray(edge_ids, dtype=np.int64)
        u, v = graph.u[self.ids], graph.v[self.ids]
        self.nodes = np.unique(np.concatenate([u, v]))                   # local node number -> graph node
        n = self.k = len(self.nodes)
        key = (np.searchsorted(self.nodes, np.minimum(u, v)).astype(np.int64) * n
               + np.searchsorted(self.nodes, np.maximum(u, v)))
        self.order = np.argsort(key, kind="stable")                      # edges grouped by node pair, in input order inside a group
        key = key[self.order]
        self.starts = np.flatnonzero(np.r_[len(key) > 0, key[1:] != key[:-1]])     # no edges: no groups
        self.ends = np.r_[self.starts[1:], len(key)]
        self._walks = {}                                                 # merged chain -> its walk (_walk)
        pair = key[self.starts]
        self.ga, self.gb = pair // max(n, 1), pair % max(n, 1)          # the two local nodes of each group, ga <= gb
        self._contract([self._local(x) for x in keep])

    def _contract(self, keep) -> None:
        """Merge the chains of nodes with two roads into one edge each (see the class), and lay out the matrix of the
        nodes that are left."""
        n, ga, gb = self.k, self.ga, self.gb
        if n == 0:                                                       # no edges: path() finds nothing
            self.inner = np.zeros(0, dtype=bool)
            return
        loop = ga == gb                                                  # a road from a node back to it: never on a route
        degree = np.bincount(ga[~loop], minlength=n) + np.bincount(gb[~loop], minlength=n)
        inner = degree == 2                                              # nodes inside a chain
        inner[[x for x in keep if x is not None]] = False
        a_in, b_in = inner[ga], inner[gb]
        direct = ~loop & ~a_in & ~b_in                                   # a road between two nodes that stay
        link = ~loop & a_in & b_in                                       # a road inside a chain
        edge = ~loop & (a_in ^ b_in)                                     # the first or last road of a chain
        # The chains: connected parts of the inner nodes. Each is a path with exactly two end roads, or a closed loop
        # without any (dropped: no route uses it).
        links = csr_matrix((np.ones(int(link.sum())), (ga[link], gb[link])), shape=(n, n))
        _, chain = connected_components(links, directed=False)
        end_groups = np.flatnonzero(edge)
        end_chain = chain[np.where(a_in[end_groups], ga[end_groups], gb[end_groups])]
        end_outer = np.where(a_in[end_groups], gb[end_groups], ga[end_groups])   # the node that stays
        by_chain = np.argsort(end_chain, kind="stable")
        first, second = by_chain[0::2], by_chain[1::2]                   # every chain has two end roads
        x, y = end_outer[first], end_outer[second]
        open_ = x != y                                                   # a chain from a node back to it: dropped
        n_direct = int(direct.sum())
        chain_id = np.full(int(chain.max()) + 1 if n else 0, -1)
        chain_id[end_chain[first][open_]] = n_direct + np.arange(int(open_.sum()))
        # super[g]: the merged edge group g belongs to (-1: none)
        self.super = np.full(len(ga), -1)
        self.super[direct] = np.arange(n_direct)
        self.super[link] = chain_id[chain[ga[link]]]
        self.super[end_groups] = chain_id[end_chain]
        sx = np.r_[ga[direct], x[open_]]
        sy = np.r_[gb[direct], y[open_]]
        self.chain_ends = np.c_[x[open_], y[open_]]                      # per merged chain: its two end nodes (local)
        self.chain_roads = np.c_[end_groups[first][open_], end_groups[second][open_]]   # and its end roads there
        self.n_direct = n_direct
        self.direct_group = np.flatnonzero(direct)
        self.inner = inner
        # Merged edges between the same two nodes form one group again; a path uses the cheapest, the first on a tie.
        self.kept = np.unique(np.r_[sx, sy]).astype(np.int64)            # local nodes left for Dijkstra, in their order
        m = self.m = len(self.kept)
        a2, b2 = np.searchsorted(self.kept, np.minimum(sx, sy)), np.searchsorted(self.kept, np.maximum(sx, sy))
        key2 = a2.astype(np.int64) * m + b2
        self.order2 = np.argsort(key2, kind="stable")
        key2 = key2[self.order2]
        self.starts2 = np.flatnonzero(np.r_[len(key2) > 0, key2[1:] != key2[:-1]])
        self.ends2 = np.r_[self.starts2[1:], len(key2)]
        self.pair2 = key2[self.starts2]
        layout = csr_matrix((np.arange(1, len(self.starts2) + 1, dtype=float), (self.pair2 // max(m, 1), self.pair2 % max(m, 1))),
                            shape=(m, m))
        self.perm = (layout.data - 1).astype(np.int64)
        self.indices, self.indptr = layout.indices, layout.indptr
        self.n_super = len(sx)
        # The two roads of every inner node, to walk along a chain when a route uses it
        g_all = np.flatnonzero(~loop)
        ends_ = np.r_[ga[g_all], gb[g_all]]
        roads = np.r_[g_all, g_all]
        at_inner = inner[ends_]
        order = np.argsort(ends_[at_inner], kind="stable")
        self.roads_of = np.full((n, 2), -1, dtype=np.int64)
        self.roads_of[np.unique(ends_[at_inner])] = roads[at_inner][order].reshape(-1, 2)

    def _local(self, node: int) -> int | None:
        i = int(np.searchsorted(self.nodes, node))
        return i if i < self.k and self.nodes[i] == node else None

    def path(self, cost: np.ndarray, s: int, t: int, bound: float = np.inf):
        """Cheapest route from s to t (kept nodes of this Network: the start and the end of the ride) with the given cost
        per graph edge. Returns (nodes, edge numbers) or None.

        bound: an upper bound on the cost of that route (route_cost of any route from s to t over these edges). Dijkstra
        then stops at it: a node farther than the cheapest route cannot be on it, and the nodes nearer than the bound are
        settled in the same order as without it, so the route is the same."""
        if s == t:
            return [s], []
        start, end = self._local(s), self._local(t)
        if start is None or end is None:                         # no usable edge touches s or t
            return None
        if self.inner[start] or self.inner[end]:                 # inside a chain: build one that keeps them
            return Network(self.graph, self.ids, keep=(s, t)).path(cost, s, t, bound)
        start2, end2 = np.searchsorted(self.kept, start), np.searchsorted(self.kept, end)
        if start2 >= self.m or self.kept[start2] != start or end2 >= self.m or self.kept[end2] != end:
            return None                                                  # no road leaves s or t
        c = cost[self.ids][self.order]
        group_cost = np.maximum(np.minimum.reduceat(c, self.starts), 1e-6) if len(c) else np.empty(0)
        on = self.super >= 0
        merged = np.bincount(self.super[on], weights=group_cost[on], minlength=self.n_super)
        merged_sorted = merged[self.order2]
        cheapest = np.minimum.reduceat(merged_sorted, self.starts2) if len(merged_sorted) else merged_sorted
        matrix = csr_matrix((cheapest[self.perm], self.indices, self.indptr), shape=(self.m, self.m))
        dist, pred = dijkstra(matrix, directed=False, indices=start2, return_predecessors=True, limit=bound)
        if not np.isfinite(dist[end2]):
            return self.path(cost, s, t) if np.isfinite(bound) else None
        hops = [end2]
        while hops[-1] != start2:
            hops.append(int(pred[hops[-1]]))
        hops.reverse()
        return self._expand(hops, c, merged_sorted)

    def _expand(self, hops, c, merged_sorted):
        """The route over the full graph, from the kept nodes Dijkstra went through."""
        nodes, groups = [int(self.kept[hops[0]])], []
        p, q = np.array(hops[:-1], dtype=np.int64), np.array(hops[1:], dtype=np.int64)
        pairs = np.searchsorted(self.pair2, np.minimum(p, q) * self.m + np.maximum(p, q))
        lo = self.starts2[pairs]
        for i in np.flatnonzero(self.ends2[pairs] - lo > 1):            # the cheapest merged edge, the first on a tie
            lo[i] += int(np.argmin(merged_sorted[lo[i]:self.ends2[pairs[i]]]))
        for a, b, sup in zip(p.tolist(), q.tolist(), self.order2[lo].tolist()):
            here, there = int(self.kept[a]), int(self.kept[b])
            if sup < self.n_direct:
                groups.append(int(self.direct_group[sup]))
                nodes.append(there)
                continue
            j = sup - self.n_direct                                     # a merged chain, walked from its first end
            walk_groups, walk_nodes = self._walk(j)
            if self.chain_ends[j, 0] == here:
                groups += walk_groups
                nodes += walk_nodes
            else:                                                       # walked from its other end
                groups += walk_groups[::-1]
                nodes += walk_nodes[-2::-1] + [int(self.chain_ends[j, 0])]
        groups = np.array(groups, dtype=np.int64)
        pick = self.starts[groups]
        for i in np.flatnonzero(self.ends[groups] - pick > 1):          # the cheapest edge of each pair, the first on a tie
            pick[i] += int(np.argmin(c[pick[i]:self.ends[groups[i]]]))
        return [int(x) for x in self.nodes[nodes]], self.ids[self.order[pick]].tolist()

    def _walk(self, j: int) -> tuple[list, list]:
        """The node pairs (groups) of merged chain j from its first end to its other end, and the nodes after the first
        end (the other end last). Computed once per chain."""
        known = self._walks.get(j)
        if known is None:
            node, g = int(self.chain_ends[j, 0]), int(self.chain_roads[j, 0])
            groups, nodes = [], []
            while True:
                groups.append(g)
                node = int(self.gb[g] if self.ga[g] == node else self.ga[g])
                nodes.append(node)
                if not self.inner[node]:
                    break
                r0, r1 = self.roads_of[node]
                g = int(r1 if r0 == g else r0)
            known = self._walks[j] = (groups, nodes)
        return known


def route_cost(cost: np.ndarray, edges) -> float:
    """What a route costs Dijkstra (each edge at least 1e-6, as in the matrices), with a margin for rounding: a safe
    bound for Network.path when the route uses only edges of that Network."""
    total = float(np.maximum(cost[edges], 1e-6).sum()) if len(edges) else 0.0
    return total * (1 + 1e-9) + 1e-9


def ellipse_mask(graph: Graph, dist_s: np.ndarray, dist_t: np.ndarray, base_length: float, detour: float) -> np.ndarray:
    """Edges that can lie on a route at most (1 + detour) x base_length long. Needs no scores."""
    through = np.minimum(dist_s[graph.u] + graph.length + dist_t[graph.v], dist_s[graph.v] + graph.length + dist_t[graph.u])
    return through <= (1 + detour) * base_length
