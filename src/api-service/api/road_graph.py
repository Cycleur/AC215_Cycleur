"""Road graph for route planning: loading, nearest-node lookup, shortest paths and the detour ellipse.

The graph is built offline by src/region-builder (with src/routing-graph) and read from a state network's tiles
(api/network.py, which joins the tiles a ride needs into one Graph with from_tables).
Every edge knows which H3 cells (resolution 10) it passes through. A route keeps to the direction of one-way streets
(OBEY_ONE_WAY; a bike may still ride the ones that are exempt for bikes, see routing-graph/attributes.py). The other street
attributes (speed limit, lighting, traffic lights, turn restrictions) are only reported about a route (conditions()), not
used to find it.

Memory: per-edge lists (shape points, H3 cells) are kept as two numpy arrays each (Ragged) and every attribute as one
array, read straight from Parquet, so an edge costs tens of bytes instead of several Python objects (Boston's inner
region: about 160 MB instead of 600 MB).
"""
import heapq
import math
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree


OBEY_ONE_WAY = True      # routes never ride against a one-way street (False: every road can be ridden both ways)
WALK_M = 30.0            # ... except that a rider may walk the bike against one this far (along the roads) from the start and the end
SAME_JUNCTION_M = 40     # signal nodes closer than this along a route belong to one junction
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone", "woodchips",
           "compacted"}


class UnknownGraphError(ValueError):
    pass


class NoRouteError(ValueError):
    """No route can be planned (the API answers 422). `code` says why, `info` gives the details:
      too_far_from_road  a point is farther than MAX_SNAP_M from any road; info: which ("start" or "end"), distance_m, nearest ([lon, lat]
                         of the nearest road node, to offer as the point instead)
      outside_coverage   a point is outside the area the road graph covers; info: which
      not_connected      no road joins the two points
      need_loop_length   the ride starts and ends at one place: it needs a length (loop_m) or a stop to be a loop
      too_large          the ride's area holds more roads than the API plans on (network.MAX_RIDE_NODES); info: nodes, max_nodes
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
    for which, metres, node in (("start", s_m, s), ("end", t_m, t)):
        if metres > COVERAGE_MARGIN_M:
            raise NoRouteError(f"The {which} is {metres:,.0f} m from the nearest road we route on. Choose a spot closer to a road.",
                               "too_far_from_road", which=which, distance_m=round(metres),
                               nearest=[round(float(graph.lon[node]), 6), round(float(graph.lat[node]), 6)])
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

def one_way(graph: Graph) -> np.ndarray | None:
    """Per edge 1 (only from u to v), -1 (only from v to u) or 0 (both ways); None when every road can be ridden both ways
    (no one-way street, no attributes, or OBEY_ONE_WAY off)."""
    if not OBEY_ONE_WAY or graph.attributes is None or "oneway" not in graph.attributes:
        return None
    cached = graph.__dict__.get("_one_way", False)
    if cached is False:
        column = graph.attributes["oneway"]
        column = np.nan_to_num(np.asarray(column, dtype=float)).astype(np.int8)      # unknown counts as both ways
        cached = graph._one_way = column if column.any() else None
    return cached


def _directed(direction) -> bool:
    return direction is not None and bool(direction.any())


def _keep_cheapest(key: np.ndarray, cost: np.ndarray, order: np.ndarray) -> np.ndarray:
    """order sorts the arcs by key (ties in input order). The indexes of the cheapest arc of each key, the first one on a
    tie, in ascending key order."""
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
    return keep


def _matrix(n, u, v, cost, ids, direction=None):
    """Sparse matrix keeping only the cheapest of several parallel edges (the first one on a tie).

    Without one-way streets (direction None or all 0) it is undirected: one entry per node pair, a < b. With them it has
    one entry per direction of travel: the cheapest edge that may be ridden from a to b, and the cheapest from b to a.
    direction: per edge 1 (u -> v only), -1 (v -> u only) or 0 (both).

    Returns (matrix, keys, kept): kept are the ids of the edges that were kept, one per entry of the matrix, in the order
    of its data. Undirected: keys are their node pairs as a * n + b, in ascending order, so the edge between two nodes is
    found with a binary search. Directed: keys is None (see _trace)."""
    a, b = np.minimum(u, v), np.maximum(u, v)
    key = a.astype(np.int64) * n + b
    order = np.argsort(key, kind="stable")
    keep = _keep_cheapest(key, cost, order)                             # the cheapest edge of each node pair
    if not _directed(direction):
        return csr_matrix((np.maximum(cost[keep], 1e-6), (a[keep], b[keep])), shape=(n, n)), key[keep], ids[keep]
    # The arcs of those edges. Where a pair has several edges and one of them is a one-way street, the cheapest edge need not
    # be the cheapest one that may be ridden in each direction: those pairs are worked out arc by arc.
    sorted_key = key[order]
    starts = np.flatnonzero(np.r_[True, sorted_key[1:] != sorted_key[:-1]])
    several = np.diff(np.r_[starts, len(key)]) > 1
    mixed = several & np.logical_or.reduceat(direction[order] != 0, starts)
    edges = keep[~mixed & (u[keep] != v[keep])]                         # loops are never on a route
    forward, backward = direction[edges] >= 0, direction[edges] <= 0
    src, dst = np.r_[u[edges][forward], v[edges][backward]], np.r_[v[edges][forward], u[edges][backward]]
    arc_edge = np.r_[edges[forward], edges[backward]]
    if mixed.any():
        members = np.sort(order[np.repeat(mixed, np.diff(np.r_[starts, len(key)]))])        # edges of those pairs, in input order
        members = members[u[members] != v[members]]
        allowed = np.c_[direction[members] >= 0, direction[members] <= 0].ravel()
        m_src, m_dst = np.c_[u[members], v[members]].ravel()[allowed], np.c_[v[members], u[members]].ravel()[allowed]
        m_edge = np.repeat(members, 2)[allowed]
        m_key = m_src.astype(np.int64) * n + m_dst
        best = _keep_cheapest(m_key, cost[m_edge], np.argsort(m_key, kind="stable"))
        src, dst, arc_edge = np.r_[src, m_src[best]], np.r_[dst, m_dst[best]], np.r_[arc_edge, m_edge[best]]
    layout = csr_matrix((np.arange(1, len(arc_edge) + 1, dtype=float), (src, dst)), shape=(n, n))      # the arcs, by row and column
    at = arc_edge[layout.data.astype(np.int64) - 1]
    return csr_matrix((np.maximum(cost[at], 1e-6), layout.indices, layout.indptr), shape=(n, n)), None, ids[at]


def _lengths(graph: Graph):
    """_matrix of the edge lengths over the whole graph. Lengths never change, so it is built once per graph (again if
    OBEY_ONE_WAY was switched)."""
    direction = one_way(graph)
    cached = graph.__dict__.get("_length_matrix")
    if cached is None or cached[0] is not direction:
        cached = graph._length_matrix = (direction, _matrix(graph.n, graph.u, graph.v, graph.length, np.arange(graph.m), direction))
    return cached[1]


def _reversed(graph: Graph):
    """The length matrix with every arc turned round: Dijkstra on it gives the distances to a node."""
    matrix = _lengths(graph)[0]
    cached = graph.__dict__.get("_length_matrix_reversed")
    if cached is None or cached[0] is not matrix:
        turned = matrix.T.tocsr()
        turned.sort_indices()
        cached = graph._length_matrix_reversed = (matrix, turned)
    return cached[1]


def _near(graph: Graph, nodes, radius: float) -> np.ndarray:
    """The nodes within radius metres along the roads of any of these nodes, ridden in either direction."""
    forward, backward = _lengths(graph)[0], _reversed(graph)
    best = {int(n): 0.0 for n in nodes}
    queue = [(0.0, n) for n in best]
    while queue:
        dist, node = heapq.heappop(queue)
        if dist > best[node]:
            continue
        for matrix in (forward, backward):
            row = slice(matrix.indptr[node], matrix.indptr[node + 1])
            for other, length in zip(matrix.indices[row].tolist(), matrix.data[row].tolist()):
                if dist + length <= radius and dist + length < best.get(other, np.inf):
                    best[other] = dist + length
                    heapq.heappush(queue, (dist + length, other))
    return np.fromiter(best, dtype=np.int64, count=len(best))


WALK_STEPS = (1.0, 4.0, 12.0)    # a ride through points that is shut in by one-way streets tries these multiples of WALK_M in turn


def walking(graph: Graph, s: int, t: int, radius: float | None = None, via=()) -> Graph:
    """The graph for a ride from node s to node t (through the nodes `via`): the same, except that the one-way streets within
    radius metres (WALK_M) of s, t or a via node may be ridden against, which a rider does by walking the bike. Without it a start or end in the middle of a
    one-way street could only be reached from its legal end, which may be a long way round.

    A shallow copy that shares every array with graph and has its own one-way directions and length matrices (the graph itself
    is shared by many rides). release() it when the length matrices are no longer needed."""
    radius = WALK_M if radius is None else radius
    direction = one_way(graph)
    if direction is None or radius <= 0:
        return graph
    matrix, _, kept = _lengths(graph)
    near = _near(graph, (s, t, *via), radius)
    free = np.flatnonzero((direction != 0) & np.isin(graph.u, near) & np.isin(graph.v, near) & (graph.u != graph.v))
    if not len(free):
        return graph
    ride = graph.__class__.__new__(graph.__class__)
    ride.__dict__.update(graph.__dict__)
    ride_direction = direction.copy()
    ride_direction[free] = 0
    ride._one_way = ride_direction if ride_direction.any() else None
    for name in ("_length_matrix", "_length_matrix_reversed", "_arcs"):
        ride.__dict__.pop(name, None)
    if ride._one_way is None:                                  # every one-way street of the graph is here: the plain graph
        return ride
    # The arcs against the one-way streets that were left out of the matrix. Where the matrix has an arc between the two nodes
    # already (a parallel road), the cheaper of the two counts.
    reverse = _reversed(graph)
    best = {}                                                  # arc -> [cost, edge, cost in the matrix or None]
    for k in free.tolist():
        a, b = int(graph.u[k]), int(graph.v[k])
        p, q = (b, a) if direction[k] == 1 else (a, b)
        if (p, q) not in best:
            at = _find(matrix, p, q)
            best[p, q] = [np.inf if at is None else matrix.data[at], None, at]
        cost = max(float(graph.length[k]), 1e-6)
        if cost < best[p, q][0]:
            best[p, q][:2] = [cost, k]
    walked = {arc: k for arc, (_, k, _) in best.items() if k is not None}
    joined, joined_reverse = matrix.copy(), reverse.copy()
    fresh = []
    for (p, q), (cost, k, at) in best.items():
        if k is None:
            continue
        if at is None:
            fresh.append((p, q, cost))
        else:
            joined.data[at] = cost
            joined_reverse.data[_find(reverse, q, p)] = cost
    if fresh:
        rows, cols, costs = (np.array(x) for x in zip(*fresh))
        extra = csr_matrix((costs, (rows.astype(np.int64), cols.astype(np.int64))), shape=matrix.shape)
        joined, joined_reverse = joined + extra, joined_reverse + extra.T.tocsr()
    ride._length_matrix = (ride_direction, (joined, None, None))
    ride._length_matrix_reversed = (joined, joined_reverse)
    ride._arcs = (matrix, kept, walked)
    return ride


def _find(matrix, row: int, column: int):
    """Where the entry (row, column) is in the data of a csr matrix with sorted indices, or None."""
    lo, hi = matrix.indptr[row], matrix.indptr[row + 1]
    at = lo + int(np.searchsorted(matrix.indices[lo:hi], column))
    return at if at < hi and matrix.indices[at] == column else None


def release(graph: Graph) -> None:
    """Let go of the length matrices of a walking() graph (they are built again if they are needed after all)."""
    for name in ("_length_matrix", "_length_matrix_reversed", "_arcs"):
        graph.__dict__.pop(name, None)


def distances(graph: Graph, source: int, limit: float = np.inf, reverse: bool = False) -> np.ndarray:
    """Length in metres from source to every node (reverse: from every node to source); inf beyond limit (the search stops
    there, which is much faster). The two only differ where there are one-way streets."""
    matrix, *_ = _lengths(graph)
    if not _directed(one_way(graph)):
        return dijkstra(matrix, directed=False, indices=source, limit=limit)
    return dijkstra(_reversed(graph) if reverse else matrix, directed=True, indices=source, limit=limit)


def shortest_tree(graph: Graph, s: int, t: int):
    """(route from s to t by length as (nodes, edge numbers) or None, length in metres from s to every node): one
    Dijkstra for both. The route is the one shortest_path(graph, graph.length, s, t) gives."""
    matrix, keys, kept = _lengths(graph)
    dist, pred = dijkstra(matrix, directed=keys is None, indices=s, return_predecessors=True)
    return _trace(graph, matrix, dist, pred, keys, kept, s, t), dist


def _trace(graph, matrix, dist, pred, keys, kept, s, t):
    if not np.isfinite(dist[t]):
        return None
    nodes = [t]
    while nodes[-1] != s:
        nodes.append(int(pred[nodes[-1]]))
    nodes.reverse()
    if keys is None:                                    # directed: the arc p -> q is in row p of the matrix
        base, base_kept, walked = graph.__dict__.get("_arcs") or (matrix, kept, {})      # see walking()
        edges = []
        for p, q in zip(nodes[:-1], nodes[1:]):
            if (p, q) in walked:
                edges.append(walked[p, q])
                continue
            row = slice(base.indptr[p], base.indptr[p + 1])
            edges.append(int(base_kept[row.start + np.searchsorted(base.indices[row], q)]))
        return nodes, edges
    p, q = np.array(nodes[:-1], dtype=np.int64), np.array(nodes[1:], dtype=np.int64)
    return nodes, kept[np.searchsorted(keys, np.minimum(p, q) * graph.n + np.maximum(p, q))].tolist()


def shortest_path(graph: Graph, cost: np.ndarray, s: int, t: int, edge_ids=None):
    """Cheapest route using only edge_ids (default: all). Returns (nodes, edge numbers) or None."""
    direction = one_way(graph)
    if edge_ids is None and cost is graph.length:
        matrix, keys, kept = _lengths(graph)
    else:
        ids = np.arange(graph.m) if edge_ids is None else np.asarray(edge_ids)
        direction = None if direction is None else direction[ids]
        matrix, keys, kept = _matrix(graph.n, graph.u[ids], graph.v[ids], cost[ids], ids, direction)
    dist, pred = dijkstra(matrix, directed=keys is None, indices=s, return_predecessors=True)
    return _trace(graph, matrix, dist, pred, keys, kept, s, t)


class Through:
    """The cheapest rides s -> via -> t over edge_ids under one cost, for any node via: one search from s and one back from
    t, however many via nodes are asked about. Each of the two legs is the route shortest_path gives for it (where two
    routes cost the same, either may come out)."""

    def __init__(self, graph: Graph, cost: np.ndarray, s: int, t: int, edge_ids):
        ids = np.asarray(edge_ids)
        direction = one_way(graph)
        matrix, keys, kept = _matrix(graph.n, graph.u[ids], graph.v[ids], cost[ids], ids,
                                     None if direction is None else direction[ids])
        directed = keys is None
        turned = matrix
        if directed:                # one key per arc, ascending as the matrix is laid out; the way to t is searched backwards
            keys = np.repeat(np.arange(graph.n, dtype=np.int64), np.diff(matrix.indptr)) * graph.n + matrix.indices
            turned = matrix.T.tocsr()
        self.from_s, self._before = dijkstra(matrix, directed=directed, indices=s, return_predecessors=True)
        self.to_t, self._after = dijkstra(turned, directed=directed, indices=t, return_predecessors=True)
        self._n, self._s, self._t, self._directed, self._keys, self._kept = graph.n, s, t, directed, keys, kept

    def path(self, via: int):
        """(nodes, edge numbers) of the ride through via, or None when s cannot reach it or it cannot reach t."""
        if not (np.isfinite(self.from_s[via]) and np.isfinite(self.to_t[via])):
            return None
        nodes = [via]
        while nodes[-1] != self._s:
            nodes.append(int(self._before[nodes[-1]]))
        nodes.reverse()
        while nodes[-1] != self._t:
            nodes.append(int(self._after[nodes[-1]]))
        p, q = np.array(nodes[:-1], dtype=np.int64), np.array(nodes[1:], dtype=np.int64)
        if not self._directed:
            p, q = np.minimum(p, q), np.maximum(p, q)
        return nodes, self._kept[np.searchsorted(self._keys, p * self._n + q)].tolist()


class Network:
    """A fixed set of edges as a graph that is built once and re-weighted for every cost vector. A search runs
    about 30 shortest paths over the same edges (the ellipse) with different costs; rebuilding the matrix each time took
    about as long as Dijkstra itself.

    Gives the same routes as shortest_path(graph, cost, s, t, edge_ids): of parallel edges (between the same two nodes) a
    path uses the cheapest, the first one in edge_ids order on a tie.

    Dijkstra runs on a smaller graph. Most nodes join exactly two roads (a bend, or where a street changes name); a route
    that enters such a node leaves it by the other road. So every chain of them becomes one edge between the nodes at its
    ends, costing the sum of its roads, and only those end nodes (and the kept ones, the start and the end of the ride)
    are left to Dijkstra. A route over a chain is the same route, road for road, as over the full graph.

    One-way streets (road_graph.one_way) make it a directed graph. A chain is ridden from one end to the other only if every
    road of it may be, and its two directions can cost differently; most roads are two-way, so the costs of the two
    directions are only worked out apart for the few node pairs that have a one-way street."""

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
        direction = one_way(graph)
        direction = None if direction is None else direction[self.ids]
        self.directed = _directed(direction)
        if self.directed:
            # Which way an edge may be ridden, in terms of its node pair: "forward" is from the lower to the higher local node.
            lower = np.searchsorted(self.nodes, u) < np.searchsorted(self.nodes, v)
            forward = (direction == 0) | (direction == np.where(lower, 1, -1))
            backward = (direction == 0) | (direction == np.where(lower, -1, 1))
            forward, backward = forward[self.order], backward[self.order]
            # Node pairs with a one-way street ("odd"): only for these can the two directions cost differently.
            self.odd = np.flatnonzero(np.logical_or.reduceat(direction[self.order] != 0, self.starts))
            size = self.ends[self.odd] - self.starts[self.odd]
            self.odd_starts = np.r_[0, np.cumsum(size)[:-1]].astype(np.int64)
            self.odd_edges = np.repeat(self.starts[self.odd] - self.odd_starts, size) + np.arange(int(size.sum()))
            self.odd_forward, self.odd_backward = forward[self.odd_edges], backward[self.odd_edges]
            self.forward, self.backward = forward, backward
            self.group_forward = np.ones(len(self.starts), bool)
            self.group_backward = np.ones(len(self.starts), bool)
            self.group_forward[self.odd] = np.logical_or.reduceat(self.odd_forward, self.odd_starts)
            self.group_backward[self.odd] = np.logical_or.reduceat(self.odd_backward, self.odd_starts)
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
        if self.directed:
            # A chain is ridden from its first end x to its other end y over roads that are each ridden from their lower to
            # their higher node ("aligned") or the other way. That depends on how far each node is from x along the chain.
            rx, ry = end_groups[first][open_], end_groups[second][open_]
            in_x, in_y = np.where(a_in[rx], ga[rx], gb[rx]), np.where(a_in[ry], ga[ry], gb[ry])    # the chain's nodes there
            hops = csr_matrix((np.ones(int(link.sum()) + len(rx)),
                               (np.r_[ga[link], n + np.arange(len(rx))], np.r_[gb[link], in_x])), shape=(n + len(rx),) * 2)
            at = dijkstra(hops, directed=False, indices=n + np.arange(len(rx)), min_only=True)[:n]
            aligned = np.ones(len(ga), bool)                             # a road between two nodes that stay: from ga to gb
            aligned[link] = at[ga[link]] < at[gb[link]]
            aligned[rx] = ga[rx] != in_x                                 # from x (the lower node) to the chain, or the other way
            aligned[ry] = ga[ry] == in_y
            self.odd_aligned = aligned[self.odd]
            on = self.super >= 0
            ok_up = np.where(aligned, self.group_forward, self.group_backward)       # may be ridden in the direction x -> y
            ok_down = np.where(aligned, self.group_backward, self.group_forward)
            sx_to_sy = np.bincount(self.super[on], weights=~ok_up[on], minlength=len(sx)) == 0
            sy_to_sx = np.bincount(self.super[on], weights=~ok_down[on], minlength=len(sx)) == 0
            self.flip = sx > sy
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
        rows, cols = self.pair2 // max(m, 1), self.pair2 % max(m, 1)       # the arcs from the lower to the higher kept node
        ids = np.arange(1, len(self.starts2) + 1, dtype=float)
        if self.directed:
            self.flip2 = self.flip[self.order2]
            low_to_high = np.where(self.flip, sy_to_sx, sx_to_sy)[self.order2]
            high_to_low = np.where(self.flip, sx_to_sy, sy_to_sx)[self.order2]
            low_to_high = np.logical_or.reduceat(low_to_high, self.starts2) if len(low_to_high) else low_to_high
            high_to_low = np.logical_or.reduceat(high_to_low, self.starts2) if len(high_to_low) else high_to_low
            layout = csr_matrix((np.r_[ids[low_to_high], ids[high_to_low] + len(ids)],
                                 (np.r_[rows[low_to_high], cols[high_to_low]], np.r_[cols[low_to_high], rows[high_to_low]])),
                                shape=(m, m))
        else:
            layout = csr_matrix((ids, (rows, cols)), shape=(m, m))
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
        on = self.super >= 0
        group_cost = np.maximum(np.minimum.reduceat(c, self.starts), 1e-6) if len(c) else np.empty(0)
        if self.directed:
            # The cost of a node pair in each direction is the same, except where there is a one-way street: inf if it may
            # not be ridden that way. A chain's cost runs from its first end x (sx) to its other end y (sy), and back.
            part = c[self.odd_edges]
            up = np.maximum(np.minimum.reduceat(np.where(self.odd_forward, part, np.inf), self.odd_starts), 1e-6)
            down = np.maximum(np.minimum.reduceat(np.where(self.odd_backward, part, np.inf), self.odd_starts), 1e-6)
            along, against = group_cost.copy(), group_cost.copy()
            along[self.odd] = np.where(self.odd_aligned, up, down)
            against[self.odd] = np.where(self.odd_aligned, down, up)
            merged_along = np.bincount(self.super[on], weights=along[on], minlength=self.n_super)
            merged_against = np.bincount(self.super[on], weights=against[on], minlength=self.n_super)
            up_sorted = np.where(self.flip2, merged_against[self.order2], merged_along[self.order2])      # low -> high kept node
            down_sorted = np.where(self.flip2, merged_along[self.order2], merged_against[self.order2])    # high -> low
            data = np.r_[np.minimum.reduceat(up_sorted, self.starts2), np.minimum.reduceat(down_sorted, self.starts2)]
            costs = (c, up_sorted, down_sorted)
        else:
            merged = np.bincount(self.super[on], weights=group_cost[on], minlength=self.n_super)
            merged_sorted = merged[self.order2]
            data = np.minimum.reduceat(merged_sorted, self.starts2) if len(merged_sorted) else merged_sorted
            costs = (c, merged_sorted, merged_sorted)
        matrix = csr_matrix((data[self.perm], self.indices, self.indptr), shape=(self.m, self.m))
        dist, pred = dijkstra(matrix, directed=self.directed, indices=start2, return_predecessors=True, limit=bound)
        if not np.isfinite(dist[end2]):
            return self.path(cost, s, t) if np.isfinite(bound) else None
        hops = [end2]
        while hops[-1] != start2:
            hops.append(int(pred[hops[-1]]))
        hops.reverse()
        return self._expand(hops, *costs)

    def _expand(self, hops, c, merged_up, merged_down):
        """The route over the full graph, from the kept nodes Dijkstra went through. c: the cost of each edge (in the order
        of self.order); merged_up, merged_down: the cost of each merged edge (in the order of self.order2) from the lower
        kept node to the higher, and back."""
        nodes, groups = [int(self.kept[hops[0]])], []
        p, q = np.array(hops[:-1], dtype=np.int64), np.array(hops[1:], dtype=np.int64)
        pairs = np.searchsorted(self.pair2, np.minimum(p, q) * self.m + np.maximum(p, q))
        lo = self.starts2[pairs]
        up = p < q                                                      # ridden from the lower to the higher kept node
        for i in np.flatnonzero(self.ends2[pairs] - lo > 1):            # the cheapest merged edge, the first on a tie
            lo[i] += int(np.argmin((merged_up if up[i] else merged_down)[lo[i]:self.ends2[pairs[i]]]))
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
        up = np.array(nodes[:-1]) < np.array(nodes[1:])                 # each road ridden from its lower to its higher node
        for i in np.flatnonzero(self.ends[groups] - pick > 1):          # the cheapest edge of each pair, the first on a tie
            first, last = pick[i], self.ends[groups[i]]
            if self.directed:
                allowed = (self.forward if up[i] else self.backward)[first:last]
                pick[i] += int(np.argmin(np.where(allowed, c[first:last], np.inf)))
            else:
                pick[i] += int(np.argmin(c[first:last]))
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
    """Edges that can lie on a route at most (1 + detour) x base_length long. Needs no scores.
    dist_s: the distances from the start; dist_t: the distances to the end (distances(..., reverse=True))."""
    along = dist_s[graph.u] + graph.length + dist_t[graph.v]               # ridden from u to v
    against = dist_s[graph.v] + graph.length + dist_t[graph.u]             # ridden from v to u
    direction = one_way(graph)
    if direction is not None:
        along = np.where(direction >= 0, along, np.inf)
        against = np.where(direction <= 0, against, np.inf)
    return np.minimum(along, against) <= (1 + detour) * base_length
