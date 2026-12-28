"""Road graphs for tests that bypass network tiles: the whole Boston test graph, which the Boston test network must
reproduce, small graphs made by hand and a fake network that serves one. literal_route is the reference for the search."""
import heapq
from functools import lru_cache
from pathlib import Path

import h3
import numpy as np
import pyarrow.parquet as pq

from api import road_graph

BOSTON_GRAPH = Path(__file__).parent / "data" / "regions" / "city_ma_boston_big" / "graph"


@lru_cache(maxsize=1)
def whole_boston() -> road_graph.Graph:
    """The Boston test region's full graph, read from its graph/ folder."""
    read = lambda name: pq.read_table(BOSTON_GRAPH / f"{name}.parquet")
    return road_graph.from_tables(read("nodes"), read("edges"), read("restrictions"))


class ToyNetwork:
    """Fake network.Network that serves one small graph for every ride. Every cell has imagery, and only the TileScore
    rows in `scores` count as precomputed."""

    def __init__(self, graph, scores=()):
        self.graph, self.scores = graph, list(scores)

    def area(self, start, end, max_detour=None, max_extra_m=None):
        return self.graph

    def imagery(self, cells) -> set:
        return set(cells)

    def precomputed(self, model_run_id, cells) -> list:
        wanted = set(cells)
        return [s for s in self.scores if s.h3_index in wanted]


def streets(edges, restrictions=(), ways=None, oneway=None, bike=None, lengths=None, at=None) -> road_graph.Graph:
    """A small graph from (u, v) pairs. Every road is its own street (way k for edge k) unless `ways` says otherwise.
    `at` gives the nodes' positions in metres; by default they lie on a line, 100 m apart. Roads are as long as they look."""
    m, n = len(edges), max(max(e) for e in edges) + 1
    kx, ky = road_graph.metres_per_degree(42.35)
    at = np.array([(100.0 * i, 0.0) for i in range(n)] if at is None else at, dtype=float)
    lon, lat = -71.1 + at[:, 0] / kx, 42.35 + at[:, 1] / ky
    u, v = np.array(edges).T
    attributes = dict(way_id=np.arange(m) if ways is None else np.array(ways), maxspeed_mph=[None] * m, lit=[None] * m, surface=[None] * m,
                      bike=[None] * m if bike is None else list(bike), oneway=np.zeros(m, np.int8) if oneway is None else np.array(oneway, np.int8))
    length = np.hypot(*(at[u] - at[v]).T) if lengths is None else np.array(lengths, dtype=float)
    cells = [[h3.latlng_to_cell((lat[a] + lat[b]) / 2, (lon[a] + lon[b]) / 2, 10)] for a, b in edges]
    return road_graph.Graph(lon, lat, u, v, length, cells, [[lon[a], lat[a], lon[b], lat[b]] for a, b in edges], attributes=attributes,
                            restrictions=tuple(restrictions))


REMEMBERED = 8          # roads literal_route looks back when there are restrictions: more than any in these tests spans


def literal_route(graph, cost, s: int, t: int, edges=None, via: int | None = None, after: int | None = None) -> float | None:
    """What the cheapest route from s to t costs, found the slow way: every ride remembers its last roads, and the turn
    restrictions are read as they are written, street by street. None when there is no route.
    `via` is a node the ride must pass on the way, `after` the road ridden to s."""
    edges = range(graph.m) if edges is None else edges
    one_way = road_graph.one_way(graph)
    way = None if graph.attributes is None else graph.attributes.get("way_id")
    path = [False] * graph.m if way is None or "bike" not in graph.attributes else [b == "path" for b in road_graph._pick(graph.attributes["bike"], np.arange(graph.m))]
    out = [[] for _ in range(graph.n)]                  # node -> (road, node at its other end)
    for k in edges:
        u, v, d = int(graph.u[k]), int(graph.v[k]), 0 if one_way is None else one_way[k]
        if u != v:
            out[u] += [(k, v)] if d >= 0 else []
            out[v] += [(k, u)] if d <= 0 else []
    here = [{int(way[k]) for k in range(graph.m) if x in (graph.u[k], graph.v[k])} if way is not None else set() for x in range(graph.n)]

    def allowed(last, x, k) -> bool:
        if last and last[-1] == k:                      # turning round on the spot
            return False
        if way is None:
            return True
        came = []                                       # the streets ridden to x, the last one last
        for e in last:
            if not came or came[-1] != way[e]:
                came.append(int(way[e]))
        wanted = []
        for f, node, to, kind, *over in graph.restrictions:
            before = [f, *(over[0] or ())] if over else [f]
            if came[-len(before):] != before or (len(before) == 1 and node != x) or (to not in here[x] and (kind == "no" or len(before) > 1)):
                continue
            if kind == "only":
                wanted.append(to)
            elif way[k] == to and (len(before) > 1 or f != to):
                return False
        return not wanted or int(way[k]) in wanted or path[k]

    remember = REMEMBERED if graph.restrictions else 1
    start = () if after is None else (after,)
    queue, seen, n = [(0.0, 0, s, start, via is None)], set(), 0
    while queue:
        total, _, x, last, passed = heapq.heappop(queue)
        if x == t and passed and n:
            return total
        if (x, last, passed) in seen:
            continue
        seen.add((x, last, passed))
        for k, y in out[x]:
            if allowed(last, x, k):
                n += 1
                heapq.heappush(queue, (total + max(cost[k], 1e-6), n, y, (*last, k)[-remember:], passed or y == via))
    return None
