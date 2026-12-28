"""Road graph for route planning: loading, nearest-node lookup, shortest paths and the detour ellipse.
Graphs are joined from a state network's tiles (api/network.py), and each edge knows the H3 cells it passes through.
Routes keep to one-way streets and turn restrictions and mostly go round stretches where the bike must be walked. Other
street attributes are only reported about a route.
"""
import heapq
import math
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree


OBEY_ONE_WAY = True      # routes never ride against a one-way street; False treats every road as two-way
OBEY_TURNS = True        # routes never make a turn that is not allowed; False ignores the turn restrictions
WALK_M = 30.0            # except that a rider may walk the bike this far along the roads from the start and end
WALK_COST = 4.0          # a metre where bikes must be walked counts like this many ridden, about 15 km/h against 4
SAME_JUNCTION_M = 40     # signal nodes closer than this along a route belong to one junction
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone", "woodchips",
           "compacted"}


class UnknownGraphError(ValueError):
    pass


class NoRouteError(ValueError):
    """No route can be planned; the API answers 422 with `code` and the details in `info`.
      too_far_from_road  a point is farther than COVERAGE_MARGIN_M from any road; info: which, distance_m, and nearest,
                         the [lon, lat] of the nearest road node to offer instead
      outside_coverage   a point is outside the area the road graph covers; info: which
      not_connected      no road joins the two points
      need_loop_length   the ride starts and ends at one place and needs a length or a stop to be a loop
      too_large          the ride's area holds more road nodes than network.MAX_RIDE_NODES; info: nodes, max_nodes
    The message is a sentence the app can show as it is."""

    def __init__(self, message: str, code: str = "not_connected", **info):
        super().__init__(message)
        self.code, self.info = code, info


COVERAGE_MARGIN_M = 500.0    # a point farther than this from every road gets too_far_from_road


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
    """Rows of different lengths in two flat arrays, with no Python object per row; row k is values[ptr[k]:ptr[k + 1]].
    Storing per-edge lists this way cut Boston's inner region from about 600 MB to 160 MB."""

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
    cells: list | Ragged   # per edge: H3 cells it passes through in travel order, as Ragged indexes into cell_list
    coords: list | Ragged  # per edge: flat [lon, lat, lon, lat, ...] from u to v
    attributes: dict | None = None    # per edge columns (ATTRIBUTES, and walk in newer files); None in old files
    signal: np.ndarray | None = None  # per node: traffic lights there
    restrictions: tuple = ()          # (from_way, via node, to_way, "no" | "only", ways in between), see turn_rules()
    cell_list: list | None = None     # the H3 cells that Ragged cells refer to (made here when cells are lists)
    ref_lat: float | None = None      # latitude for metres per degree, default the nodes' mean. A network's tiles share
                                      # one, so any part of it measures distances exactly like the whole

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

    @cached_property
    def walked(self) -> np.ndarray | None:
        """Per edge: whether bikes must be walked there. None when nothing says so."""
        walk = (self.attributes or {}).get("walk")
        return None if walk is None or not walk.any() else walk == 1

    @cached_property
    def effort(self) -> np.ndarray:
        """The metres of every edge as the search counts them, more where the bike must be walked."""
        return self.length if self.walked is None else np.where(self.walked, WALK_COST * self.length, self.length)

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
        speed, lit, surface, bike = (pick(n) for n in ("maxspeed_mph", "lit", "surface", "bike"))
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
            "walk_m": 0 if self.walked is None else round(float(length[self.walked[edges]].sum())),
            "restricted_turns": _broken(self, _signed_turns(self), nodes, edges),
        }


ATTRIBUTES = ("way_id", "maxspeed_mph", "lit", "surface", "bike", "oneway")
RESTRICTION_COLUMNS = ("from_way", "via", "to_way", "kind", "via_ways")      # via_ways: not in older files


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
        attributes=({name: _column(edges[name]) for name in (*ATTRIBUTES, "walk") if name in edges.column_names}
                    if all(n in edges.column_names for n in ATTRIBUTES) else None),
        signal=nodes["signal"].to_numpy().astype(bool) if "signal" in nodes.column_names else None,
        restrictions=tuple(zip(*(rules[c].to_pylist() for c in RESTRICTION_COLUMNS if c in rules.column_names))) if rules is not None else (),
        cell_list=[found[i] for i in order], ref_lat=ref_lat)


# Turn restrictions. An arc is a road ridden in one direction: arc 2k goes from u to v of edge k, arc 2k + 1 from v to u.

MAX_RUN = 60             # give up on a restriction whose two streets are more roads apart than this


class Turns(NamedTuple):
    """The turns that are not allowed, as arcs that may not be ridden one after the other."""
    pairs: np.ndarray    # turns at one junction, sorted: first arc * 2m + next arc
    runs: dict           # first arc -> [run of arcs]: turns over a short road, as between the two sides of a divided street


def turn_rules(graph: Graph) -> Turns | None:
    """The turns a ride on this graph keeps to; None without any, or when OBEY_TURNS is off."""
    if not OBEY_TURNS:
        return None
    return graph.__dict__["_ride_turns"] if "_ride_turns" in graph.__dict__ else _signed_turns(graph)


def _signed_turns(graph: Graph) -> Turns | None:
    """The turns the graph's restrictions forbid, whatever the ride, worked out once per graph."""
    if "_turns" not in graph.__dict__:
        graph._turns = _read_restrictions(graph)
    return graph._turns


def _read_restrictions(graph: Graph) -> Turns | None:
    """The restrictions, written from street to street, as arcs.

    A "no" rule forbids the way from one street into another. An "only" rule forbids every other street there, but not a
    bike path, since the sign is about the streets. When it leads into a road closed to bikes, which the graph leaves out,
    that is every street. Turning round on the spot is not listed: no search does it."""
    if not graph.restrictions or not graph.attributes or "way_id" not in graph.attributes:
        return None
    way, (u, v) = np.asarray(graph.attributes["way_id"]), (graph.u, graph.v)
    rules = [(f, via, t, kind, tuple(over[0] or ()) if over else ()) for f, via, t, kind, *over in graph.restrictions]
    junctions = list({via for _, via, *_ in rules})
    streets = list({w for f, _, t, _, over in rules for w in (f, t, *over)})
    near = np.flatnonzero((np.isin(way, streets) | np.isin(u, junctions) | np.isin(v, junctions)) & (u != v))
    out = defaultdict(lambda: defaultdict(list))        # node -> street -> the arcs that leave the node by it
    nodes_of = defaultdict(set)
    for k, a, b, w in zip(near.tolist(), u[near].tolist(), v[near].tolist(), way[near].tolist()):
        out[a][w].append(2 * k)
        out[b][w].append(2 * k + 1)
        nodes_of[w].update((a, b))

    def end(arc):
        return int(u[arc >> 1] if arc & 1 else v[arc >> 1])

    def over_roads(come, over, to_way):
        """The runs with the fewest roads from arc `come` over the streets `over`, in that order, into to_way."""
        queue = deque([((come,), 0)])                   # the arcs so far, and how many of the streets were reached
        while queue:
            run, i = queue.popleft()
            here = out[end(run[-1])]
            if i == len(over) and to_way in here:
                return [(*run, arc) for arc in here[to_way]]
            if len(run) < MAX_RUN:
                queue.extend(((*run, arc), j) for j in (i, i + 1) if 1 <= j <= len(over)
                             for arc in here.get(over[j - 1], ()) if arc != run[-1] ^ 1 and arc not in run)
        return []

    banned, only = set(), defaultdict(set)
    for f, via, t, kind, over in rules:
        if over:
            starts = [arc ^ 1 for x in nodes_of[f] & nodes_of[over[0]] for arc in out[x][f]]
            found = [run for come in starts for run in over_roads(come, over, t)]
        else:
            found = [(arc ^ 1, leave) for arc in out[via].get(f, ()) for leave in out[via].get(t, ())]
        found = [run for run in found if run[-1] != run[-2] ^ 1]
        if kind == "only":
            for arc in () if over else out[via].get(f, ()):
                only.setdefault((arc ^ 1,), set())
            for run in found:
                only[run[:-1]].add(run[-1])
        elif over or f != t:                            # from a street into itself is a U-turn rule, or straight on
            banned.update(found)
    bike = graph.attributes.get("bike")
    for come, allowed in only.items():
        others = [arc for arcs in out[end(come[-1])].values() for arc in arcs if arc not in allowed and arc != come[-1] ^ 1]
        kinds = [None] * len(others) if bike is None else _pick(bike, np.array(others, dtype=np.int64) >> 1)
        banned.update((*come, arc) for arc, kind in zip(others, kinds) if kind != "path")
    pairs = sorted(run[0] * 2 * graph.m + run[1] for run in banned if len(run) == 2)
    runs = defaultdict(list)
    for run in sorted(run for run in banned if len(run) > 2):
        runs[run[0]].append(run)
    return Turns(np.array(pairs, dtype=np.int64), dict(runs)) if banned else None


def _ends(graph: Graph, arcs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The nodes these arcs start and end at."""
    edges, back = arcs >> 1, (arcs & 1).astype(bool)
    return np.where(back, graph.v[edges], graph.u[edges]), np.where(back, graph.u[edges], graph.v[edges])


def _broken(graph: Graph, rules: Turns | None, nodes, edges) -> int:
    """How many turns of a route, given as nodes and edge numbers, the rules forbid."""
    if rules is None or len(edges) < 2:
        return 0
    edges = np.asarray(edges, dtype=np.int64)
    arcs = 2 * edges + (graph.u[edges] != np.asarray(nodes)[:-1])
    count = int(np.isin(arcs[:-1] * 2 * graph.m + arcs[1:], rules.pairs).sum())
    if rules.runs:
        arcs = arcs.tolist()
        count += sum(tuple(arcs[i:i + len(run)]) == run for i, arc in enumerate(arcs) for run in rules.runs.get(arc, ()))
    return count


def turns_allowed(graph: Graph, nodes, edges) -> bool:
    """Whether a ride on this graph may make every turn of this route."""
    return not _broken(graph, turn_rules(graph), nodes, edges)


def _copy(graph: Graph, **changes) -> Graph:
    """A shallow copy that shares every array."""
    copy = graph.__class__.__new__(graph.__class__)
    copy.__dict__.update(graph.__dict__, **changes)
    return copy


def ignoring_turns(graph: Graph) -> Graph:
    """The graph with every turn allowed, for a ride the restrictions leave no way at all."""
    return _copy(graph, _ride_turns=None)


def _away_from(graph: Graph, rules: Turns | None, nodes: np.ndarray) -> Turns | None:
    """The rules without the turns made at these nodes; the same object when there are none."""
    if rules is None:
        return None
    far = ~np.isin(_ends(graph, rules.pairs // (2 * graph.m))[1], nodes)
    runs = {arc: kept for arc, part in rules.runs.items()
            if (kept := [run for run in part if not np.isin(_ends(graph, np.array(run[:-1]))[1], nodes).any()])}
    if far.all() and sum(map(len, runs.values())) == sum(map(len, rules.runs.values())):
        return rules
    return Turns(rules.pairs[far], runs)


# Shortest paths, with scipy. Distances over the whole graph go from node to node and only know the one-way streets; the
# routes themselves are found from road to road (Network), where the turn restrictions count too.

def one_way(graph: Graph) -> np.ndarray | None:
    """Per edge: 1 for u to v only, -1 for v to u only, 0 for both ways.
    None when every road can be ridden both ways, including when attributes are missing or OBEY_ONE_WAY is off."""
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
    """Index of the cheapest arc per key, the first on a tie, in ascending key order. `order` sorts the arcs by key, stably."""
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
    """Sparse cost matrix keeping only the cheapest of parallel edges, the first one on a tie.

    Without one-way streets it is undirected, with one entry per node pair a < b. With them it has one entry per direction
    of travel, the cheapest edge that may be ridden that way. `direction` is per edge as in one_way().

    Returns (matrix, keys, kept), where kept holds the edge ids in the order of the matrix data. Undirected keys are the
    node pairs a * n + b in ascending order, for binary search; directed keys are None, see _trace."""
    a, b = np.minimum(u, v), np.maximum(u, v)
    key = a.astype(np.int64) * n + b
    order = np.argsort(key, kind="stable")
    keep = _keep_cheapest(key, cost, order)                             # the cheapest edge of each node pair
    if not _directed(direction):
        return csr_matrix((np.maximum(cost[keep], 1e-6), (a[keep], b[keep])), shape=(n, n)), key[keep], ids[keep]
    # Where a pair has several edges and one is one-way, the cheapest edge need not be the cheapest rideable one in each
    # direction, so those pairs are worked out arc by arc.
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
    """_matrix of the edge lengths over the whole graph. Lengths never change, so it is built once per graph, and again
    only if OBEY_ONE_WAY changes."""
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
    """The graph for a ride from s to t through `via`, where the rider may walk the bike within `radius` metres of those
    nodes: against a one-way street, and through a junction whatever turn that is. Otherwise a start in the middle of a
    one-way street could only be reached from its legal end, which may be a long way round.

    Returns a shallow copy that shares every array with graph but has its own one-way directions, turn rules and length
    matrices, since the graph itself is shared by many rides. release() it when the matrices are no longer needed."""
    radius = WALK_M if radius is None else radius
    direction, rules = one_way(graph), turn_rules(graph)
    if radius <= 0 or (direction is None and rules is None):
        return graph
    matrix, _, kept = _lengths(graph)
    near = _near(graph, (s, t, *via), radius)
    free = np.zeros(0, dtype=np.int64)
    if direction is not None:
        free = np.flatnonzero((direction != 0) & np.isin(graph.u, near) & np.isin(graph.v, near) & (graph.u != graph.v))
    turns = _away_from(graph, rules, near)
    if not len(free) and turns is rules:
        return graph
    ride = _copy(graph, _ride_turns=turns)
    if not len(free):
        return ride                                            # the lengths are those of the shared graph
    ride_direction = direction.copy()
    ride_direction[free] = 0
    ride._one_way = ride_direction if ride_direction.any() else None
    for name in _MATRICES:
        ride.__dict__.pop(name, None)
    ride._own_matrices = True
    if ride._one_way is None:                                  # every one-way street is freed, so the ride is undirected
        return ride
    # Add the arcs against the freed one-way streets. Where the matrix already has an arc between the two nodes, as for a
    # parallel road, the cheaper one counts.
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


_MATRICES = ("_length_matrix", "_length_matrix_reversed", "_arcs")


def release(graph: Graph) -> None:
    """Free the length matrices of a walking() graph if it has its own; they are rebuilt if needed again."""
    if "_own_matrices" in graph.__dict__:
        for name in _MATRICES:
            graph.__dict__.pop(name, None)


def distances(graph: Graph, source: int, limit: float = np.inf, reverse: bool = False) -> np.ndarray:
    """Metres from source to every node, or with `reverse` from every node to source; inf beyond `limit`.
    Stopping at the limit is much faster. The two directions differ only where there are one-way streets."""
    matrix, *_ = _lengths(graph)
    if not _directed(one_way(graph)):
        return dijkstra(matrix, directed=False, indices=source, limit=limit)
    return dijkstra(_reversed(graph) if reverse else matrix, directed=True, indices=source, limit=limit)


def shortest_tree(graph: Graph, s: int, t: int):
    """The shortest route from s to t as (nodes, edge numbers) or None, and the metres from s to every node.
    The route keeps to the turn restrictions and counts walking as `effort` does. Should the restrictions leave no way at
    all, it is the shortest one without them, see ignoring_turns(). The metres know neither: no ride to a node is shorter."""
    matrix, keys, kept = _lengths(graph)
    dist, pred = dijkstra(matrix, directed=keys is None, indices=s, return_predecessors=True)
    path = _trace(graph, matrix, dist, pred, keys, kept, s, t)
    if path is not None:
        walks = graph.walked is not None and graph.walked[path[1]].any()
        if walks or not turns_allowed(graph, *path):
            path = _easier_route(graph, s, t, float(dist[t]), dist) or path
    return path, dist


def _easier_route(graph: Graph, s: int, t: int, length: float, dist: np.ndarray):
    """The route of the least effort from s to t that keeps to the turn restrictions, or None. `length` is that of the
    shortest way of all and `dist` the metres from s to every node.
    It is searched for among the roads that lie on a ride of at most `reach` metres. Found within that reach, no road
    outside can make it easier."""
    found = None
    for reach in (1.1 * length + 500, 2 * length + 2000, 4 * length + 8000):
        back = distances(graph, t, reach, reverse=True)
        roads = np.flatnonzero(ellipse_mask(graph, dist, back, length, reach / length - 1))
        found = Network(graph, roads, keep=(s, t)).path(graph.effort, s, t)
        if found is not None and graph.effort[found[1]].sum() <= reach:
            break
    return found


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
    return Network(graph, np.arange(graph.m) if edge_ids is None else edge_ids, keep=(s, t)).path(cost, s, t)


class Network:
    """A fixed set of edges, built once and re-weighted for every cost vector, since a search runs about 30 shortest paths
    over the same edges.

    Routes are searched from road to road instead of from node to node, so it is known which road a ride comes from. They
    keep to one-way streets and turn restrictions and never turn round on the spot. Most roads lead on to just one other,
    so each chain of such roads becomes one step costing their sum, and Dijkstra runs on these steps."""

    def __init__(self, graph: Graph, edge_ids, keep=()):
        """`keep` lists the nodes where routes start and end. path() between other nodes builds a Network that keeps them."""
        self.graph, self.ids = graph, np.asarray(edge_ids, dtype=np.int64)
        ids = self.ids[graph.u[self.ids] != graph.v[self.ids]]           # a road back to its own node is on no route
        direction, rules = one_way(graph), turn_rules(graph)
        d = np.zeros(len(ids), np.int8) if direction is None else direction[ids]
        arcs = np.r_[2 * ids[d >= 0], 2 * ids[d <= 0] + 1]
        self.tail, self.head = _ends(graph, arcs)
        # Every arc b that may follow an arc a: it leaves the node where a ends
        by_tail = np.argsort(self.tail, kind="stable")
        first = np.r_[0, np.cumsum(np.bincount(self.tail, minlength=graph.n))]        # node -> its slice of by_tail
        count = first[self.head + 1] - first[self.head]
        a = np.repeat(np.arange(len(arcs)), count)
        b = by_tail[np.arange(len(a)) - np.repeat(np.cumsum(count) - count, count) + np.repeat(first[self.head], count)]
        allowed = arcs[b] != arcs[a] ^ 1                                  # turning round on the spot is not
        if rules is not None:
            starts_rule = np.zeros(2 * graph.m, bool)
            starts_rule[rules.pairs // (2 * graph.m)] = True
            check = np.flatnonzero(starts_rule[arcs[a]])
            allowed[check] &= ~np.isin(arcs[a[check]] * 2 * graph.m + arcs[b[check]], rules.pairs)
        a, b = a[allowed], b[allowed]
        self.plain = len(arcs)                                            # the arcs after these are copies for the longer rules
        if rules is not None and rules.runs:
            arcs, a, b = self._remember_runs(arcs, a, b, rules.runs)
        self.arcs, self.edge = arcs, arcs >> 1
        self._merge(a, b, sorted({int(x) for x in keep}))

    def _remember_runs(self, arcs, a, b, runs):
        """Rules over a short road: copies of the roads inside a run, which stand for being there after the roads before
        them, so the last turn of the run can be left out. Returns arcs, a and b with the copies added."""
        where = np.full(2 * self.graph.m, -1)
        where[arcs] = np.arange(len(arcs))
        full = {tuple(where[list(run)].tolist()) for part in runs.values() for run in part}
        full = {run for run in full if min(run) >= 0}
        inside = sorted({run[:i] for run in full for i in range(2, len(run))}, key=len)
        copy = {run: len(arcs) + i for i, run in enumerate(inside)}
        if not inside:
            return arcs, a, b
        last = np.array([run[-1] for run in inside])
        lo, hi = np.searchsorted(a, last), np.searchsorted(a, last, "right")            # a is sorted
        more_a, more_b = [], []
        for run, i, j in zip(inside, lo, hi):
            for arc in b[i:j].tolist():
                now = (*run, arc)
                tails = [now[k:] for k in range(len(now) - 1)]                           # what may be the start of a run
                if not any(tail in full for tail in tails):
                    more_a.append(copy[run])
                    more_b.append(next((copy[tail] for tail in tails if tail in copy), arc))
        for run in inside:
            if len(run) == 2:                                                            # into the first road of the run
                i, j = np.searchsorted(a, (run[0], run[0] + 1))
                b[i:j][b[i:j] == run[1]] = copy[run]
        self.tail, self.head = np.r_[self.tail, self.tail[last]], np.r_[self.head, self.head[last]]
        return np.r_[arcs, arcs[last]], np.r_[a, more_a].astype(np.int64), np.r_[b, more_b].astype(np.int64)

    def _merge(self, a, b, keep) -> None:
        """Merge arcs that only follow one another into steps, and lay out which steps may follow which, with one more row
        per kept node for the steps that leave it."""
        size = len(self.arcs)
        stop = np.zeros(self.graph.n, bool)
        stop[keep] = True
        only = ((np.bincount(a, minlength=size)[a] == 1) & (np.bincount(b, minlength=size)[b] == 1)
                & ~stop[self.head[a]])                                    # a leads only to b, and b follows only a
        self.next = np.full(size, -1)
        self.next[a[only]] = b[only]
        begins = np.ones(size, bool)
        begins[b[only]] = False
        self.n, self.step = 0, np.zeros(0, dtype=np.int32)                # arc -> its step
        if size:
            links = csr_matrix((np.ones(int(only.sum())), (a[only], b[only])), shape=(size, size))
            self.n, self.step = connected_components(links, directed=False)
        self.first = np.full(self.n, -1)                                  # step -> its first arc; -1: a circle nothing enters
        self.first[self.step[begins]] = np.flatnonzero(begins)
        ends = np.flatnonzero((self.next < 0) & stop[self.head])
        self.row = {node: self.n + i for i, node in enumerate(keep)}
        self.leaving = {node: self.step[np.flatnonzero(self.tail[:self.plain] == node)] for node in keep}
        self.arriving = {node: self.step[ends[self.head[ends] == node]] for node in keep}
        self.follow = (self.step[a[~only]], self.step[b[~only]])
        self._layouts = {}
        self._walks = {}

    def _layout(self, back: bool) -> tuple[np.ndarray, np.ndarray]:
        """Sparse matrix structure (indices, indptr): row i lists the steps that may follow step i, or with `back` the steps
        it may follow. The last rows are the kept nodes, with the steps that leave them, or with `back` arrive there."""
        if back not in self._layouts:
            rows, cols = self.follow[::-1] if back else self.follow
            at = self.arriving if back else self.leaving
            rows = np.concatenate([rows, *(np.full(len(at[node]), row) for node, row in self.row.items())])
            cols = np.concatenate([cols, *(at[node] for node in self.row)])
            order = np.argsort(rows, kind="stable")
            size = self.n + len(self.row)
            self._layouts[back] = cols[order].astype(np.int32), np.r_[0, np.cumsum(np.bincount(rows, minlength=size))].astype(np.int32)
        return self._layouts[back]

    def weights(self, cost: np.ndarray) -> np.ndarray:
        """The cost of every step."""
        return np.bincount(self.step, weights=np.maximum(cost[self.edge], 1e-6), minlength=self.n)

    def search(self, weights: np.ndarray, rows, bound: float = np.inf, back: bool = False):
        """Dijkstra from a row (or several) of the layout: the cost of reaching the end of every step, that step included,
        and the step before it. With `back`, the cost from the start of every step, and the step after it."""
        indices, indptr = self._layout(back)
        size = len(indptr) - 1
        matrix = csr_matrix((weights[indices], indices, indptr), shape=(size, size))
        return dijkstra(matrix, directed=True, indices=rows, return_predecessors=True, limit=bound)

    def path(self, cost: np.ndarray, s: int, t: int, bound: float = np.inf, after: int | None = None):
        """Cheapest route from s to t with the given cost per graph edge, as (nodes, edge numbers) or None.

        `bound` is an upper bound on that route's cost, such as route_cost of any route from s to t over these edges, where
        Dijkstra stops. `after` is the edge ridden to s when the ride goes on from there without a stop, so the turn at s
        counts too."""
        if s == t:
            return [s], []
        if s not in self.row or t not in self.row:
            return Network(self.graph, self.ids, keep=(s, t)).path(cost, s, t, bound, after)
        start = self.row[s]
        if after is not None:
            into = np.flatnonzero(self.arcs == 2 * after + (self.graph.v[after] != s))
            start = int(self.step[into[0]]) if len(into) else start
        dist, before = self.search(self.weights(cost), start, bound)
        last = self._cheapest(self.arriving[t], dist)
        if last is None:
            return self.path(cost, s, t, after=after) if np.isfinite(bound) else None
        return self._ride(self._steps(before, last, start)[::-1])

    @staticmethod
    def _cheapest(steps, cost) -> int | None:
        """The step that costs least, the first on a tie, or None when none can be reached."""
        best = int(steps[np.argmin(cost[steps])]) if len(steps) else None
        return best if best is not None and np.isfinite(cost[best]) else None

    @staticmethod
    def _steps(before, step: int, start: int) -> list[int]:
        """The steps from `step` back to `start`, without it."""
        steps = []
        while step != start:
            steps.append(step)
            step = int(before[step])
        return steps

    def _ride(self, steps) -> tuple[list, list]:
        """The nodes and edges of a route given as steps."""
        arcs = []
        for step in steps:
            if step not in self._walks:                                   # its arcs, worked out once
                walk, arc = [], int(self.first[step])
                while arc >= 0:
                    walk.append(arc)
                    arc = int(self.next[arc])
                self._walks[step] = walk
            arcs += self._walks[step]
        return [int(self.tail[arcs[0]]), *self.head[arcs].tolist()], self.edge[arcs].tolist()

    def between(self, cost: np.ndarray, stops) -> dict:
        """{(i, j): (nodes, edges)}: the cheapest route from stops[i] to stops[j], all kept nodes, where there is one."""
        rows = [self.row[int(x)] for x in stops]
        dist, before = self.search(self.weights(cost), rows)
        found = {}
        for i, row in enumerate(rows):
            for j, stop in enumerate(stops):
                last = self._cheapest(self.arriving[int(stop)], dist[i]) if i != j else None
                if last is not None:
                    found[i, j] = self._ride(self._steps(before[i], last, row)[::-1])
        return found


class Through:
    """Cheapest rides s -> via -> t over a Network that keeps s and t, under one cost, for any node via, from one search out
    of s and one back from t. The ride goes on through via: it does not turn round there."""

    def __init__(self, network: Network, cost: np.ndarray, s: int, t: int):
        self.network, self.s, self.t = network, s, t
        weights = network.weights(cost)
        out, self._before = network.search(weights, network.row[s])
        back, self._after = network.search(weights, network.row[t], back=True)
        self._over = out[:network.n] + back[:network.n] - weights          # the cheapest ride over every step
        self.last = network._cheapest(network.arriving[t], out)            # the last step of the cheapest ride, via or not
        self.cost = np.full(network.graph.n, np.inf)                       # per node: the cheapest ride through it
        np.minimum.at(self.cost, network.head, self._over[network.step])
        self.cost[[s, t]] = np.inf if self.last is None else out[self.last]

    def path(self, via: int):
        """(nodes, edge numbers) of the ride through via, or None when there is none."""
        net = self.network
        step = self.last if via in (self.s, self.t) else net._cheapest(net.step[net.head == via], self._over)
        if step is None:
            return None
        rest = net._steps(self._after, step, net.row[self.t])[1:]
        return net._ride(net._steps(self._before, step, net.row[self.s])[::-1] + rest)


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
