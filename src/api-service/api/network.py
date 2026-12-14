"""Road networks of a whole state, stored in tiles, of which a ride reads only the part it needs.

Built by src/region-builder with src/routing-graph/tiles.py (the format is described there) in
gs://<bucket>/networks/<network>/. Tiles are H3 cells (resolution 6, about 36 km2). Every region the app serves is listed in
a network's network.json and routed on that network: the API has no other road graph, and a region no network lists is not
served (not in /regions, UnknownGraphError for a ride or a place search).

For a ride, area() joins the tiles around the two points into one Graph, the same kind of graph route_search works on:
  1. the tiles on the line between the two points, and one ring of tiles around them;
  2. the shortest route on those, of length L;
  3. every tile that touches the ellipse in which a route of the allowed length can lie (sum of the straight distances to
     the two points at most (1 + detour) x L), and one ring around them. A straight line is never longer than a road, so
     no allowed route leaves these tiles. Adding tiles can only shorten L, and so shrink the ellipse: one step is enough.
A ride whose tiles hold more than NETWORK_MAX_RIDE_NODES road nodes (network.json lists each tile's) is refused before any
of them is read (NoRouteError too_large): its graph would not fit in the API's memory.
Nothing is read ahead: the tiles of a ride are read when the ride is planned, READ_THREADS files at a time. Tiles and joined
graphs are kept in memory (least recently used first out; NETWORK_MAX_TILES tiles, NETWORK_MAX_NODES nodes). network.json
lists the tiles that have cells and, per model, scores (cell_tiles, score_tiles): the files of other tiles are not looked
for. Each request's log says how many tiles it read and how long that took (graph_tiles_read, graph_read_ms, ...).

Colours and matches are measured against the model's yardstick (api/yardstick.py), not against the network: the
baselines/ folder that tiles.py writes is not read by the API.

NETWORKS_ROOT=<folder> reads the same layout from disk (the tests: tests/data/networks). Without it, networks come from the
bucket, unless REGIONS_ROOT is set (regions from disk): then there are no networks, and no region is served.
"""
import json
import math
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.auth.exceptions import GoogleAuthError

from api import loops, regions, road_graph, route_search
from api.logging import record_fields, request_context
from api.road_graph import Graph, NoRouteError
from api.schemas import DIMENSION_NAMES, TileScore

ROOT = os.getenv("NETWORKS_ROOT")
MAX_TILES = int(os.getenv("NETWORK_MAX_TILES", "400"))   # graph tiles kept in memory (a tile is a few MB)
MAX_GRAPHS = 4                  # joined graphs kept (one per set of tiles)
# Nodes of the joined graphs kept, here and in routing's prepared rides (about 650 bytes a node: a ride across Greater
# Boston joins about a million). The newest graph is always kept.
MAX_NODES = int(os.getenv("NETWORK_MAX_NODES", "3000000"))
# The most road nodes one ride may join. Planning a ride takes about 1 GB per million nodes at its peak (measured on the
# Massachusetts network, December 2026: 64 km Boston-Worcester 2.1 million nodes, 2.7 GB; a 200 km loop through Worcester
# and Taunton 5.1 million, 4.9 GB). 4 million is a ride of about 140 km (Boston-Springfield, 3.6 million), or the densest
# 300 tiles around Boston: with the caches above it stays within the API's 8 GiB.
MAX_RIDE_NODES = int(os.getenv("NETWORK_MAX_RIDE_NODES", "4000000"))
TOO_LARGE = "This ride covers too large an area for us to plan. Try a shorter ride, or stops closer together."
MAX_CELL_TILES = 400            # tiles of cells with imagery, and of scores, kept
EXTRA_RINGS = 3                 # rings of tiles added when the two points are not yet joined, before giving up
SAMPLE_M = 1000.0               # spacing of the points that find the tiles under the ellipse (a tile is about 3.5 km across)
READ_THREADS = 16               # files read at the same time (reading waits on the network, not on the CPU)
NODE_COLUMNS = ["node", "lon", "lat", "signal"]
EDGE_COLUMNS = ["edge", "u", "v", "length_m", "cells", "coords", *road_graph.ATTRIBUTES]


def _read(network_id: str, rel: str) -> bytes | None:
    """One file of a network; None if it does not exist."""
    try:
        if ROOT:
            return (Path(ROOT) / network_id / rel).read_bytes()
        return regions._bucket().blob(f"networks/{network_id}/{rel}").download_as_bytes(timeout=120)
    except (FileNotFoundError, NotFound):
        return None
    except (GoogleAPIError, GoogleAuthError, OSError) as exc:
        raise regions.RegionLoadError(f"Unable to read {rel} of network {network_id}") from exc


def _table(network_id: str, rel: str, columns=None) -> pa.Table | None:
    data = _read(network_id, rel)
    if data is None:
        return None
    file = pq.ParquetFile(BytesIO(data))
    return file.read(columns=None if columns is None else [c for c in columns if c in file.schema_arrow.names])


def _parallel(fn, items) -> list:
    """fn(item) for every item, READ_THREADS at a time, in the order of items."""
    items = list(items)
    if len(items) <= 1:
        return [fn(item) for item in items]
    with ThreadPoolExecutor(min(READ_THREADS, len(items)), thread_name_prefix="network-read") as pool:
        return list(pool.map(fn, items))


def _note_read(kind: str, count: int, started: float) -> None:
    """Add to the request's log how many tiles of a kind (graph, cell, score) were read and how long it took."""
    if count:
        context = request_context.get() or {}
        record_fields(**{f"{kind}_tiles_read": context.get(f"{kind}_tiles_read", 0) + count,
                         f"{kind}_read_ms": round(context.get(f"{kind}_read_ms", 0) + (time.perf_counter() - started) * 1000)})


def _names() -> list[str]:
    if ROOT:
        return sorted(p.parent.name for p in Path(ROOT).glob("*/network.json"))
    if regions.ROOT:
        return []
    try:
        blobs = regions._bucket().list_blobs(prefix="networks/", match_glob="networks/*/network.json")
        return sorted(b.name.split("/")[1] for b in blobs)
    except (GoogleAPIError, GoogleAuthError, OSError) as exc:
        raise regions.RegionLoadError("Unable to list the road networks. Check API storage credentials and bucket access.") from exc


_networks: dict | None = None        # region id -> Network, read once
_lock = threading.Lock()


def _served() -> dict:
    """{region id: its Network}, read once."""
    global _networks
    with _lock:
        if _networks is None:
            found = {}
            for name in _names():
                network = Network(name)
                found.update({region: network for region in network.info.get("regions", [])})
            _networks = found
        return _networks


def of_region(region_id: str) -> "Network | None":
    """The network that serves this region, or None (no network lists it: the region is not served)."""
    if not re.fullmatch(r"[a-z0-9_]+", region_id):
        return None
    return _served().get(region_id)


def serving(region_id: str) -> "Network":
    """The network this region is routed on. UnknownGraphError when no network lists it."""
    net = of_region(region_id)
    if net is None:
        raise road_graph.UnknownGraphError(f"No road network serves region: {region_id}")
    return net


def served() -> list[str]:
    """Every region some network lists: the regions the app serves."""
    return sorted(_served())


def clear() -> None:
    """Forget every network read so far (tests)."""
    global _networks
    with _lock:
        _networks = None


def _cache_put(cache: OrderedDict, key, value, limit: int):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


class Network:
    def __init__(self, network_id: str):
        data = _read(network_id, "network.json")
        if data is None:
            raise regions.RegionLoadError(f"No network.json for network {network_id}")
        self.id, self.info = network_id, json.loads(data)
        self.res = int(self.info["tile_res"])
        self.tiles = frozenset(self.info["tiles"])
        # road nodes per tile, as network.json lists them (a tile also counts the far ends of its edges); none in an old one
        listed = self.info["tiles"]
        self.tile_nodes = ({t: int(v["nodes"]) for t, v in listed.items() if isinstance(v, dict) and "nodes" in v}
                           if isinstance(listed, dict) else {})
        # The tiles with cells, and per model with scores; None (look for every tile) in a network.json written before
        self.cell_tiles = frozenset(self.info["cell_tiles"]) if "cell_tiles" in self.info else None
        self.score_tiles = ({run: frozenset(t) for run, t in self.info["score_tiles"].items()}
                            if "score_tiles" in self.info else None)
        self._tiles: OrderedDict = OrderedDict()        # tile -> (nodes, edges) as pyarrow Tables
        self._graphs: OrderedDict = OrderedDict()       # frozenset of tiles -> Graph
        self._imagery: OrderedDict = OrderedDict()      # tile -> set of cells with an aerial tile
        self._scores: OrderedDict = OrderedDict()       # (model run, tile) -> ({cell: row}, matrix) or None
        self._rules = None
        self._lock = threading.RLock()

    # ---------- the graph ----------

    def _read_tile(self, tile: str):
        nodes = _table(self.id, f"graph/{tile}/nodes.parquet", NODE_COLUMNS)
        edges = _table(self.id, f"graph/{tile}/edges.parquet", EDGE_COLUMNS)
        if nodes is None or edges is None:
            raise regions.RegionLoadError(f"Tile {tile} of network {self.id} is missing")
        return nodes, edges

    def _tiles_of(self, tiles) -> list:
        """(nodes, edges) of every tile, in the order given: those not in memory are read at the same time."""
        with self._lock:
            kept = {}
            for tile in tiles:
                if tile in self._tiles:
                    self._tiles.move_to_end(tile)
                    kept[tile] = self._tiles[tile]
        missing = [tile for tile in tiles if tile not in kept]
        started = time.perf_counter()
        read = dict(zip(missing, _parallel(self._read_tile, missing)))
        _note_read("graph", len(missing), started)
        with self._lock:
            for tile, part in read.items():
                _cache_put(self._tiles, tile, part, MAX_TILES)
        return [kept.get(tile) or read[tile] for tile in tiles]

    def _restrictions(self) -> pa.Table:
        if self._rules is None:
            rules = _table(self.id, "restrictions.parquet", ["from_way", "via", "to_way", "kind"])
            self._rules = rules if rules is not None else pa.table(
                {"from_way": pa.array([], pa.int64()), "via": pa.array([], pa.int64()), "to_way": pa.array([], pa.int64()),
                 "kind": pa.array([], pa.string())})
        return self._rules

    def graph(self, tiles) -> Graph:
        """These tiles joined into one Graph. Nodes and edges are numbered from 0 in the order of their network-wide
        numbers (graph.node_ids, graph.edge_ids)."""
        key = frozenset(tiles) & self.tiles
        with self._lock:
            if key in self._graphs:
                self._graphs.move_to_end(key)
                return self._graphs[key]
        size = sum(self.tile_nodes.get(tile, 0) for tile in key)        # road nodes, before any tile is read
        if size > MAX_RIDE_NODES:
            record_fields(ride_nodes=size)
            raise NoRouteError(TOO_LARGE, "too_large", nodes=size, max_nodes=MAX_RIDE_NODES)
        parts = self._tiles_of(sorted(key))
        nodes = pa.concat_tables([n for n, _ in parts], promote_options="permissive")
        edges = pa.concat_tables([e for _, e in parts], promote_options="permissive")
        ids, first = np.unique(nodes["node"].to_numpy(), return_index=True)      # a tile repeats the far ends of its edges
        nodes = nodes.take(first)
        edges = edges.take(np.argsort(edges["edge"].to_numpy(), kind="stable"))
        for name in ("u", "v"):
            local = np.searchsorted(ids, edges[name].to_numpy())
            edges = edges.set_column(edges.schema.get_field_index(name), name, pa.array(local, pa.int64()))
        rules = self._restrictions()
        via = rules["via"].to_numpy()
        inside = np.isin(via, ids)
        rules = rules.filter(pa.array(inside))
        rules = rules.set_column(rules.schema.get_field_index("via"), "via",
                                 pa.array(np.searchsorted(ids, via[inside]), pa.int64()))
        graph = road_graph.from_tables(nodes, edges, rules, ref_lat=self.info.get("ref_lat"))
        graph.node_ids, graph.edge_ids, graph.tiles = ids, edges["edge"].to_numpy(), key
        pa.default_memory_pool().release_unused()
        with self._lock:
            _cache_put(self._graphs, key, graph, MAX_GRAPHS)
            while len(self._graphs) > 1 and sum(g.n for g in self._graphs.values()) > MAX_NODES:
                self._graphs.popitem(last=False)
        return graph

    def tile_of(self, lon: float, lat: float) -> str:
        return h3.latlng_to_cell(lat, lon, self.res)

    def warm(self, lon: float, lat: float, rings: int, model_run_id: str) -> int:
        """Read the roads, precomputed scores and aerial-cell lists of the tiles within `rings` of a point into memory, so
        the first ride there does not wait for them (presentation mode, api/showcase.py). Returns how many tiles."""
        tiles = sorted(self._ring({self.tile_of(lon, lat)}, rings) & self.tiles)
        self._tiles_of(tiles)
        cells = [h3.cell_to_center_child(tile, self.res + 1) for tile in tiles]     # one cell of a tile reads its tables
        self.precomputed(model_run_id, cells)
        self.imagery(cells)
        return len(tiles)

    @staticmethod
    def _ring(tiles, k: int = 1) -> set:
        return {near for tile in tiles for near in h3.grid_disk(tile, k)}

    def _line(self, start, end) -> set:
        """The tiles on the straight line between two points."""
        a, b = self.tile_of(*start), self.tile_of(*end)
        try:
            return set(h3.grid_path_cells(a, b))
        except h3.H3BaseException:                      # no grid path (rare, across a pentagon): sample the line
            steps = max(2, int(_metres(start, end) // SAMPLE_M) + 2)
            return {self.tile_of(start[0] + (end[0] - start[0]) * f, start[1] + (end[1] - start[1]) * f)
                    for f in np.linspace(0, 1, steps)}

    def ellipse_tiles(self, a, b, reach: float) -> set:
        """Every tile that touches the ellipse of points whose straight distances to a and b (lon, lat) add up to at most
        reach metres, and one ring around them."""
        kx, ky = road_graph.metres_per_degree((a[1] + b[1]) / 2)
        ax, ay, bx, by = a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky
        half_major = max(reach, math.hypot(bx - ax, by - ay)) / 2
        focal = math.hypot(bx - ax, by - ay) / 2
        half_minor = math.sqrt(max(half_major ** 2 - focal ** 2, 0.0))
        angle = math.atan2(by - ay, bx - ax)
        xs = np.arange(-half_major, half_major + SAMPLE_M, SAMPLE_M).clip(-half_major, half_major)
        ys = np.arange(-half_minor, half_minor + SAMPLE_M, SAMPLE_M).clip(-half_minor, half_minor)
        gx, gy = np.meshgrid(xs, ys)
        inside = (gx / max(half_major, 1e-9)) ** 2 + (gy / max(half_minor, 1e-9)) ** 2 <= 1 + 1e-9      # both 0: a ride that goes nowhere
        t = np.linspace(0, 2 * math.pi, max(16, int(2 * math.pi * half_major // SAMPLE_M) + 1), endpoint=False)
        px = np.r_[gx[inside], half_major * np.cos(t)]
        py = np.r_[gy[inside], half_minor * np.sin(t)]
        cx, cy = (ax + bx) / 2, (ay + by) / 2
        lon = (cx + px * math.cos(angle) - py * math.sin(angle)) / kx
        lat = (cy + px * math.sin(angle) + py * math.cos(angle)) / ky
        return self._ring({self.tile_of(x, y) for x, y in zip(lon, lat)})

    @staticmethod
    def _base(graph, s, t, via=(), radius=None):
        """The shortest route from s to t as a ride takes it (road_graph.walking, also at the via nodes), or None."""
        ride = road_graph.walking(graph, s, t, radius, via=via)
        try:
            return road_graph.shortest_path(ride, ride.length, s, t)
        finally:
            if ride is not graph:
                road_graph.release(ride)

    def area(self, start, end, max_detour=None, max_extra_m=None) -> Graph:
        """The graph a ride from start to end (lon, lat) is planned on: every road an allowed route can use.
        NoRouteError: outside_coverage, too_far_from_road or not_connected."""
        for which, point in (("start", start), ("end", end)):
            if not self._ring({self.tile_of(*point)}) & self.tiles:
                raise NoRouteError(f"The {which} is outside the area we cover.", "outside_coverage", which=which)
        wanted = self._ring(self._line(start, end)) & self.tiles
        graph = self.graph(wanted)
        s, _, t, _ = road_graph.snap_points(graph, start, end)
        base = self._base(graph, s, t)
        for _ in range(EXTRA_RINGS):
            if base is not None:
                break
            wanted = self._ring(wanted) & self.tiles                    # the road between them goes around: look wider
            graph = self.graph(wanted)
            s, _, t, _ = road_graph.snap_points(graph, start, end)
            base = self._base(graph, s, t)
        if base is None:
            raise NoRouteError("No road connects the start and the destination.", "not_connected")
        length = float(graph.length[base[1]].sum())
        reach = (1 + route_search.detour_limit(length, max_detour, max_extra_m)) * length
        need = self.ellipse_tiles((graph.lon[s], graph.lat[s]), (graph.lon[t], graph.lat[t]), reach) & self.tiles
        return graph if need <= wanted else self.graph(wanted | need)

    def _covered(self, points) -> None:
        for i, point in enumerate(points):
            if not self._ring({self.tile_of(*point)}) & self.tiles:
                which = "start" if i == 0 else "end" if i == len(points) - 1 else "via"
                raise NoRouteError(f"The {which} is outside the area we cover.", "outside_coverage", which=which, index=i)

    def area_through(self, points, max_detour=None, max_extra_m=None) -> Graph:
        """The graph a ride through points (lon, lat) is planned on (route_search.prepare_through): the tiles along every leg and
        under the ellipses in which a leg of an allowed ride lies. The ride's base route is not known yet; it is taken to be at
        most loops.BASE_BOUND times as long as the plain legs together."""
        self._covered(points)
        pairs = list(zip(points[:-1], points[1:]))
        wanted = set()
        for a, b in pairs:
            wanted |= self._line(a, b)
        wanted = self._ring(wanted) & self.tiles
        for attempt in range(EXTRA_RINGS + 1):
            graph = self.graph(wanted)
            nodes = loops.snap_all(graph, points)
            bases = None
            for step in road_graph.WALK_STEPS:                        # a start or a via point inside a one-way maze: walk farther
                bases = [self._base(graph, a, b, nodes, step * road_graph.WALK_M) if a != b else ([a], []) for a, b in zip(nodes[:-1], nodes[1:])]
                if all(base is not None for base in bases):
                    break
            if all(base is not None for base in bases):
                break
            if attempt == EXTRA_RINGS:
                raise NoRouteError("No road connects these points.", "not_connected")
            wanted = self._ring(wanted) & self.tiles                    # the road between them goes around: look wider
        plain = [float(graph.length[base[1]].sum()) for base in bases]
        total = sum(plain)
        extra = (1 + route_search.detour_limit(total, max_detour, max_extra_m)) * loops.BASE_BOUND * total - total
        need = set()
        for (a, b), (p, q), length in zip(pairs, zip(nodes[:-1], nodes[1:]), plain):
            if p != q:
                need |= self.ellipse_tiles((graph.lon[p], graph.lat[p]), (graph.lon[q], graph.lat[q]), length + extra)
        need &= self.tiles
        return graph if need <= wanted else self.graph(wanted | need)

    def area_loop(self, start, loop_m: float) -> Graph:
        """The graph a loop of about loop_m metres from start (lon, lat) is planned on: the tiles within
        loops.search_radius of it (route_search.prepare_loop)."""
        self._covered([start, start])
        wanted = self._ring({self.tile_of(*start)}) & self.tiles
        graph = self.graph(wanted)
        s, _, _, _ = road_graph.snap_points(graph, start, start)
        need = self.ellipse_tiles((graph.lon[s], graph.lat[s]), (graph.lon[s], graph.lat[s]), 2 * loops.search_radius(loop_m)) & self.tiles
        return graph if need <= wanted else self.graph(wanted | need)

    # ---------- cells and scores ----------

    def _by_tile(self, cells) -> dict:
        groups = {}
        for cell in cells:
            groups.setdefault(h3.cell_to_parent(cell, self.res), []).append(cell)
        return groups

    def _cell_tables(self, kind: str, cache: OrderedDict, key, tiles, listed, read_one, convert) -> dict:
        """{tile: convert(its table), or None without one} for these tiles: from memory, else read at the same time.
        key(tile): the cache key. listed: the tiles that have a file (None: unknown, look for all)."""
        with self._lock:
            known = {tile: cache[key(tile)] for tile in tiles if key(tile) in cache}
        missing = [tile for tile in tiles if tile not in known]
        read = [tile for tile in missing if listed is None or tile in listed]
        started = time.perf_counter()
        tables = _parallel(read_one, read)
        _note_read(kind, len(read), started)
        fresh = {tile: None for tile in missing} | {tile: None if t is None else convert(t) for tile, t in zip(read, tables)}
        with self._lock:
            for tile, value in fresh.items():
                _cache_put(cache, key(tile), value, MAX_CELL_TILES)
        return known | fresh

    def imagery(self, cells) -> set:
        """Those of the cells that have an aerial tile: the only ones the Model Service can score."""
        groups = self._by_tile(cells)
        have = self._cell_tables("cell", self._imagery, lambda tile: tile, list(groups), self.cell_tiles,
                                 lambda tile: _table(self.id, f"cells/{tile}.parquet", ["h3_index"]),
                                 lambda t: set(t["h3_index"].to_pylist()))
        return {c for tile, group in groups.items() if have[tile] for c in group if c in have[tile]}

    def precomputed(self, model_run_id: str, cells) -> list[TileScore]:
        """The scores computed in advance by this model for those of the cells that have one."""
        groups = self._by_tile(cells)
        listed = None if self.score_tiles is None else self.score_tiles.get(model_run_id, frozenset())
        found = self._cell_tables("score", self._scores, lambda tile: (model_run_id, tile), list(groups), listed,
                                  lambda tile: _table(self.id, f"scores/{model_run_id}/{tile}.parquet"),
                                  lambda t: ({h: i for i, h in enumerate(t["h3_index"].to_pylist())},
                                             np.array([t[name].to_numpy() for name in DIMENSION_NAMES], float).T))
        out = []
        for tile, group in groups.items():
            if found[tile] is None:
                continue
            row, X = found[tile]
            out += [TileScore(h3_index=c, scores=dict(zip(DIMENSION_NAMES, X[row[c]].tolist()))) for c in group if c in row]
        return out


def _metres(a, b) -> float:
    kx, ky = road_graph.metres_per_degree((a[1] + b[1]) / 2)
    return math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * ky)
