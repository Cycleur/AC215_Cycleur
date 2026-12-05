"""Road networks of a whole state, stored in tiles, of which a ride reads only the part it needs.

Built by src/region-builder with src/routing-graph/tiles.py (the format is described there) in
gs://<bucket>/networks/<network>/. Tiles are H3 cells (resolution 6, about 36 km2). A region listed in a network's
network.json is routed on its network; any other region on its own graph (road_graph.load).

For a ride, area() joins the tiles around the two points into one Graph, the same kind of graph route_search works on:
  1. the tiles on the line between the two points, and one ring of tiles around them;
  2. the shortest route on those, of length L;
  3. every tile that touches the ellipse in which a route of the allowed length can lie (sum of the straight distances to
     the two points at most (1 + detour) x L), and one ring around them. A straight line is never longer than a road, so
     no allowed route leaves these tiles. Adding tiles can only shorten L, and so shrink the ellipse: one step is enough.
Tiles and joined graphs are kept in memory (least recently used first out; NETWORK_MAX_TILES tiles, NETWORK_MAX_NODES nodes).

Colours and matches are measured against the network's baseline: a fixed sample of 2,000 scored cells
(baselines/sample.parquet) with each model's scores of it (baselines/<model_run_id>.parquet). For a model without that
file, the Model Service scores the sample once (docs/routing/baseline-experiment.md).

NETWORKS_ROOT=<folder> reads the same layout from disk. Without it, networks come from the bucket, unless REGIONS_ROOT is set
(regions from disk, as in the tests): then there are no networks.
"""
import json
import math
import os
import re
import threading
import time
from collections import OrderedDict
from io import BytesIO
from pathlib import Path

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.auth.exceptions import GoogleAuthError

from api import model_client, regions, road_graph, route_search
from api.logging import log_event
from api.road_graph import Graph, NoRouteError
from api.schemas import DIMENSION_NAMES, Tile, TileScore

ROOT = os.getenv("NETWORKS_ROOT")
MAX_TILES = int(os.getenv("NETWORK_MAX_TILES", "400"))   # graph tiles kept in memory (a tile is a few MB)
MAX_GRAPHS = 4                  # joined graphs kept (one per set of tiles)
# Nodes of the joined graphs kept, here and in routing's prepared rides (about 650 bytes a node: a ride across Greater
# Boston joins about a million). The newest graph is always kept.
MAX_NODES = int(os.getenv("NETWORK_MAX_NODES", "3000000"))
MAX_CELL_TILES = 400            # tiles of cells with imagery, and of scores, kept
EXTRA_RINGS = 3                 # rings of tiles added when the two points are not yet joined, before giving up
SAMPLE_M = 1000.0               # spacing of the points that find the tiles under the ellipse (a tile is about 3.5 km across)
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


def _names() -> list[str]:
    if ROOT:
        return sorted(p.parent.name for p in Path(ROOT).glob("*/network.json"))
    if regions.ROOT:
        return []
    try:
        blobs = regions._bucket().list_blobs(prefix="networks/", match_glob="networks/*/network.json")
        return sorted(b.name.split("/")[1] for b in blobs)
    except (GoogleAPIError, GoogleAuthError, OSError) as exc:
        raise regions.RegionLoadError("Unable to list the road networks") from exc


_networks: dict | None = None        # region id -> Network, read once
_lock = threading.Lock()


def of_region(region_id: str) -> "Network | None":
    """The network that serves this region, or None (the region is routed on its own graph)."""
    global _networks
    if not re.fullmatch(r"[a-z0-9_]+", region_id):
        return None
    with _lock:
        if _networks is None:
            found = {}
            for name in _names():
                network = Network(name)
                found.update({region: network for region in network.info.get("regions", [])})
            _networks = found
        return _networks.get(region_id)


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
        self._tiles: OrderedDict = OrderedDict()        # tile -> (nodes, edges) as pyarrow Tables
        self._graphs: OrderedDict = OrderedDict()       # frozenset of tiles -> Graph
        self._imagery: OrderedDict = OrderedDict()      # tile -> set of cells with an aerial tile
        self._scores: OrderedDict = OrderedDict()       # (model run, tile) -> ({cell: row}, matrix) or None
        self._baselines: dict = {}                      # model run -> (cells, 15) matrix
        self._rules = None
        self._lock = threading.RLock()
        self._baseline_lock = threading.Lock()          # one first scoring of the sample at a time

    # ---------- the graph ----------

    def _tile(self, tile: str):
        with self._lock:
            if tile in self._tiles:
                self._tiles.move_to_end(tile)
                return self._tiles[tile]
        nodes = _table(self.id, f"graph/{tile}/nodes.parquet", NODE_COLUMNS)
        edges = _table(self.id, f"graph/{tile}/edges.parquet", EDGE_COLUMNS)
        if nodes is None or edges is None:
            raise regions.RegionLoadError(f"Tile {tile} of network {self.id} is missing")
        with self._lock:
            _cache_put(self._tiles, tile, (nodes, edges), MAX_TILES)
        return nodes, edges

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
        parts = [self._tile(t) for t in sorted(key)]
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
        inside = (gx / half_major) ** 2 + (gy / max(half_minor, 1e-9)) ** 2 <= 1 + 1e-9
        t = np.linspace(0, 2 * math.pi, max(16, int(2 * math.pi * half_major // SAMPLE_M) + 1), endpoint=False)
        px = np.r_[gx[inside], half_major * np.cos(t)]
        py = np.r_[gy[inside], half_minor * np.sin(t)]
        cx, cy = (ax + bx) / 2, (ay + by) / 2
        lon = (cx + px * math.cos(angle) - py * math.sin(angle)) / kx
        lat = (cy + px * math.sin(angle) + py * math.cos(angle)) / ky
        return self._ring({self.tile_of(x, y) for x, y in zip(lon, lat)})

    def area(self, start, end, max_detour=None, max_extra_m=None) -> Graph:
        """The graph a ride from start to end (lon, lat) is planned on: every road an allowed route can use.
        NoRouteError: outside_coverage, too_far_from_road or not_connected."""
        for which, point in (("start", start), ("end", end)):
            if not self._ring({self.tile_of(*point)}) & self.tiles:
                raise NoRouteError(f"The {which} is outside the area we cover.", "outside_coverage", which=which)
        wanted = self._ring(self._line(start, end)) & self.tiles
        graph = self.graph(wanted)
        s, _, t, _ = road_graph.snap_points(graph, start, end)
        base = road_graph.shortest_path(graph, graph.length, s, t)
        for _ in range(EXTRA_RINGS):
            if base is not None:
                break
            wanted = self._ring(wanted) & self.tiles                    # the road between them goes around: look wider
            graph = self.graph(wanted)
            s, _, t, _ = road_graph.snap_points(graph, start, end)
            base = road_graph.shortest_path(graph, graph.length, s, t)
        if base is None:
            raise NoRouteError("No road connects the start and the destination.", "not_connected")
        length = float(graph.length[base[1]].sum())
        reach = (1 + route_search.detour_limit(length, max_detour, max_extra_m)) * length
        need = self.ellipse_tiles((graph.lon[s], graph.lat[s]), (graph.lon[t], graph.lat[t]), reach) & self.tiles
        return graph if need <= wanted else self.graph(wanted | need)

    def box_tiles(self, bbox) -> set:
        """The tiles of the network that touch a box [west, south, east, north]."""
        w, s, e, n = bbox
        kx, ky = road_graph.metres_per_degree((s + n) / 2)
        lon = np.linspace(w, e, max(2, int((e - w) * kx // SAMPLE_M) + 2))
        lat = np.linspace(s, n, max(2, int((n - s) * ky // SAMPLE_M) + 2))
        return self._ring({self.tile_of(x, y) for x in lon for y in lat}) & self.tiles

    def preload(self, bbox) -> int:
        """Read the graph tiles of a box [west, south, east, north] ahead of the first ride there. Returns how many."""
        tiles = sorted(self.box_tiles(bbox))[:MAX_TILES]
        for tile in tiles:
            self._tile(tile)
        return len(tiles)

    # ---------- cells and scores ----------

    def _by_tile(self, cells) -> dict:
        groups = {}
        for cell in cells:
            groups.setdefault(h3.cell_to_parent(cell, self.res), []).append(cell)
        return groups

    def imagery(self, cells) -> set:
        """Those of the cells that have an aerial tile: the only ones the Model Service can score."""
        found = set()
        for tile, group in self._by_tile(cells).items():
            with self._lock:
                have = self._imagery.get(tile)
            if have is None:
                table = _table(self.id, f"cells/{tile}.parquet", ["h3_index"])
                have = set(table["h3_index"].to_pylist()) if table is not None else set()
                with self._lock:
                    _cache_put(self._imagery, tile, have, MAX_CELL_TILES)
            found.update(c for c in group if c in have)
        return found

    def precomputed(self, model_run_id: str, cells) -> list[TileScore]:
        """The scores computed in advance by this model for those of the cells that have one."""
        out = []
        for tile, group in self._by_tile(cells).items():
            key = (model_run_id, tile)
            with self._lock:
                known = key in self._scores
                found = self._scores.get(key)
            if not known:
                table = _table(self.id, f"scores/{model_run_id}/{tile}.parquet")
                found = None if table is None else ({h: i for i, h in enumerate(table["h3_index"].to_pylist())},
                                                    np.array([table[name].to_numpy() for name in DIMENSION_NAMES], float).T)
                with self._lock:
                    _cache_put(self._scores, key, found, MAX_CELL_TILES)
            if found is None:
                continue
            row, X = found
            out += [TileScore(h3_index=c, scores=dict(zip(DIMENSION_NAMES, X[row[c]].tolist()))) for c in group if c in row]
        return out


    def baseline(self, model_run_id: str) -> np.ndarray | None:
        """The yardstick for colours and matches: (cells, 15) scores of the baseline sample by this model, in
        DIMENSION_NAMES order. Read from baselines/<model_run_id>.parquet; without it the Model Service scores the sample
        once (an error if it cannot score most of it). None only when the network has no sample."""
        with self._baseline_lock:
            if model_run_id in self._baselines:
                return self._baselines[model_run_id]
            table = _table(self.id, f"baselines/{model_run_id}.parquet")
            if table is not None:
                X = np.array([table[name].to_numpy() for name in DIMENSION_NAMES], float).T
            else:
                sample = _table(self.id, "baselines/sample.parquet", ["h3_index"])
                if sample is None:
                    return None
                started = time.perf_counter()
                cells = sample["h3_index"].to_pylist()
                rows = [r for r in model_client.predict([Tile(h3_index=c) for c in cells]) if r.scores]
                if len(rows) < len(cells) / 2:
                    raise model_client.ModelServiceError(
                        f"The Model Service scored {len(rows)} of the {len(cells)} baseline cells of network {self.id}")
                X = np.array([[r.scores.get(name, np.nan) for name in DIMENSION_NAMES] for r in rows], float)
                log_event("baseline_scored", f"Scored the baseline sample of {self.id} with model {model_run_id}", network=self.id,
                          model_run_id=model_run_id, cells=len(rows), latency_ms=round((time.perf_counter() - started) * 1000))
            X = X[~np.isnan(X).any(axis=1)]
            self._baselines[model_run_id] = X
            return X


def preload_in_background(region_id: str) -> threading.Thread:
    """Read the tiles of a region's box in the background, so the first ride there does not wait for them (the API calls it
    at start-up for the default region). Does nothing for a region without a network."""
    def work():
        try:
            net = of_region(region_id)
            bbox = regions.info(region_id).get("bbox") if net is not None else None
            if bbox:
                started = time.perf_counter()
                count = net.preload(bbox)
                log_event("network_preloaded", f"Read {count} tiles of {net.id} for {region_id}", network=net.id, region=region_id,
                          tiles=count, latency_ms=round((time.perf_counter() - started) * 1000))
        except Exception as exc:                          # the first ride reads them instead
            log_event("network_preload_failed", f"Could not read the tiles for {region_id}: {exc}", severity="WARNING",
                      region=region_id, error_type=type(exc).__name__)

    thread = threading.Thread(target=work, name="network-preload", daemon=True)
    thread.start()
    return thread


def _metres(a, b) -> float:
    kx, ky = road_graph.metres_per_degree((a[1] + b[1]) / 2)
    return math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * ky)
