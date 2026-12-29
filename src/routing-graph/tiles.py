# A road network cut into H3 resolution-6 tiles (about 36 km2), so the API reads only the part of it a ride needs
# (api-service/api/network.py). An edge lives in the tile of its u node, and a tile's nodes include the far ends of its
# edges, so any set of tiles joins into one graph by node number. A resolution-10 cell belongs to its parent's tile.
#
# Layout under one folder, local or gs://:
#   network.json                          tiles and counts, regions served, source, plus cell_tiles and score_tiles so the
#                                         API only opens files that exist; ref_lat unless the network has several states
#   graph/<tile>/nodes.parquet            node (network-wide number), lon, lat, signal
#   graph/<tile>/edges.parquet            edge (network-wide number), u, v and the other columns of build_graph.py
#   restrictions.parquet                  from_way, via (node number), to_way, kind, via_ways, hours, for the whole network;
#                                         and the tile of via when the network is made of states
#   cells/<tile>.parquet                  h3_index of the cells with an aerial tile, the only ones the Model Service can score
#   scores/<model_run_id>/<tile>.parquet  h3_index and the 15 precomputed scores
#
# The roads come from OSM files of one state each (region-builder's network-build). The whole country would need over a
# terabyte of memory at once, so every state is built alone (write_state) and join puts them together: node numbers are
# OSM's own, the same in every file, and Geofabrik's files hold the roads that cross a border whole, on both sides of it.
#   states/<state>/                       one state until then: state.json, islands.parquet, restrictions.parquet and its
#                                         nodes and edges in numbered files, each holding the rows of some tiles
#
# sync (network-sync) adds the cells and scores of the regions the network serves, and listing a region in network.json
# is what makes the API route it on the network.
#
#   python tiles.py from-region --region-dir <regions>/city_ma_greater_boston --out <networks>/us_ma --network us_ma
#   python tiles.py sync --out <networks>/us_ma --region-dir <regions>/city_ma_greater_boston [--region-dir ...]
import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import fsspec
import h3
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from build_graph import islands

TILE_RES = 6
BLOCK_EDGES = 1_000_000   # edges per file of a state that waits to be joined, about 60 MB
BLOCKS_KEPT = 8           # of those files, in memory while joining
WRITERS = 64              # files written at once: on gs:// a file is a request. 16 take twice as long, 128 are no faster
TRIES = 3                 # a file that fails is written again (after 5 s, then 10 s) before the error is raised
GS_TIMEOUT = (300, 60)    # seconds per gs:// request in total and per read. Without it a request on a dropped
                          # connection waits forever, which once stalled a sync for hours.


def node_tiles(lat, lon, res=TILE_RES) -> np.ndarray:
    """The tile of every node."""
    return np.array([h3.latlng_to_cell(y, x, res) for y, x in zip(lat, lon)], dtype=object)


def cell_tiles(cells, res=TILE_RES) -> np.ndarray:
    """The tile of every H3 cell: its parent at the tile resolution."""
    return np.array([h3.cell_to_parent(c, res) for c in cells], dtype=object)


def _positions(numbers, wanted) -> np.ndarray:
    """Where each of the wanted node numbers stands in numbers."""
    order = np.argsort(numbers, kind="stable")
    at = order[np.searchsorted(numbers, wanted, sorter=order).clip(max=len(numbers) - 1)]
    assert (numbers[at] == wanted).all(), "an edge ends at a node that is not in the table"
    return at


def _rows_by_tile(nodes: pd.DataFrame, edges: pd.DataFrame, res) -> tuple[np.ndarray, list]:
    """The tile of every node, and [(tile, rows of its nodes and of the far ends of its edges, rows of its edges)]."""
    assert nodes["node"].is_unique, "a node is in the table twice"
    numbers = nodes["node"].to_numpy()
    u, v = (_positions(numbers, edges[end].to_numpy()) for end in ("u", "v"))
    where = node_tiles(nodes["lat"].to_numpy(), nodes["lon"].to_numpy(), res)
    node_groups = pd.DataFrame({"tile": where}).groupby("tile").indices                 # {tile: positions}, in one pass
    edge_groups = pd.DataFrame({"tile": where[u]}).groupby("tile").indices
    none = np.array([], dtype=np.int64)
    rows = []
    for tile in sorted(node_groups):
        own = np.sort(edge_groups.get(tile, none))
        rows.append((tile, np.union1d(node_groups[tile], v[own]), own))
    return where, rows


def _numbered(edges: pd.DataFrame) -> pd.DataFrame:
    edges = edges.reset_index(drop=True)
    return edges if "edge" in edges else edges.assign(edge=np.arange(len(edges), dtype=np.int64))[["edge", *edges.columns]]


def split(nodes: pd.DataFrame, edges: pd.DataFrame, res=TILE_RES) -> dict:
    """{tile: (nodes, edges)} as pyarrow Tables that keep the network-wide node, edge, u and v numbers.
    Every tile shares the whole graph's schema, so tiles join into one table."""
    edges = _numbered(edges)
    all_nodes = pa.Table.from_pandas(nodes.reset_index(drop=True), preserve_index=False)
    all_edges = pa.Table.from_pandas(edges, preserve_index=False)
    return {tile: (all_nodes.take(ids), all_edges.take(own)) for tile, ids, own in _rows_by_tile(nodes, edges, res)[1]}


def _path(root, *parts) -> str:
    return "/".join([str(root).rstrip("/"), *parts])


def _write_bytes(data: bytes, path: str) -> None:
    """To a local path, or to gs:// in one request, tried TRIES times."""
    if "://" not in path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
        return
    fs, p = _fs(path)
    for attempt in range(1, TRIES + 1):
        try:
            fs.pipe_file(p, data)
            return
        except Exception as e:
            if attempt == TRIES:
                raise
            print(f"writing {path} failed ({type(e).__name__}: {e}); trying again", flush=True)
            time.sleep(5 * attempt)


def _write_parquet(table, path: str) -> None:
    """A pyarrow Table or a DataFrame, to a local path or gs:// (with gcsfs)."""
    table = table if isinstance(table, pa.Table) else pa.Table.from_pandas(table, preserve_index=False)
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    _write_bytes(sink.getvalue().to_pybytes(), path)


def _write_parquets(tables: dict) -> None:
    """{path: table}, WRITERS files at a time. The first error is raised once the files already started are done."""
    with ThreadPoolExecutor(WRITERS) as ex:
        list(ex.map(lambda item: _write_parquet(item[1], item[0]), tables.items()))


def _fs(path):
    """(filesystem, path inside it) for a local path or gs:// (whose requests give up after GS_TIMEOUT)."""
    path = str(path)
    if not path.startswith("gs://"):
        return fsspec.core.url_to_fs(path)
    import aiohttp
    total, answer = GS_TIMEOUT
    return fsspec.core.url_to_fs(path, requests_timeout=aiohttp.ClientTimeout(total=total, sock_read=answer))


def _read_parquet(path: str, columns=None, filters=None) -> pa.Table:
    fs, p = _fs(path)
    return pq.read_table(BytesIO(fs.cat_file(p)), columns=columns, filters=filters)


def _read_json(path: str) -> dict:
    with fsspec.open(str(path), "r") as f:
        return json.load(f)


def _remove_others(folder: str, keep: set) -> None:
    """Delete what an earlier run left in folder (files or tile folders) whose name is not in keep."""
    fs, p = _fs(folder)
    if fs.exists(p):
        old = [q for q in fs.ls(p, detail=False) if q.rstrip("/").rsplit("/", 1)[-1] not in keep]
        if old:
            fs.rm(old, recursive=True)


def _write_json(data: dict, path: str) -> None:
    _write_bytes(json.dumps(data, indent=2).encode(), path)


def _describe(network, name, res, regions, source, tiles: dict, nodes: int, km: float) -> dict:
    """What network.json says about the graph. tiles is {tile: (its nodes, far ends included, and edges)}."""
    return {"network": network, "name": name or network, "tile_res": res, "regions": sorted(regions), "source": source,
            "graph": {"nodes": nodes, "edges": sum(e for _, e in tiles.values()), "km": round(km, 1)},
            "tiles": {tile: {"nodes": n, "edges": e} for tile, (n, e) in sorted(tiles.items())},
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def write_graph(out, network: str, nodes: pd.DataFrame, edges: pd.DataFrame, restrictions: pd.DataFrame, regions=(),
                name=None, source=None, res=TILE_RES) -> dict:
    """Write the graph tiles, restrictions and network.json, removing tiles of an earlier graph. Returns network.json's
    content. A new graph renumbers nodes and edges, so the API must restart to read it."""
    parts = split(nodes, edges, res)
    _write_parquets({_path(out, "graph", tile, name): table for tile, (n, e) in parts.items()
                     for name, table in (("nodes.parquet", n), ("edges.parquet", e))})
    _remove_others(_path(out, "graph"), set(parts))
    _write_parquet(restrictions, _path(out, "restrictions.parquet"))
    info = _describe(network, name, res, regions, source, {tile: (n.num_rows, e.num_rows) for tile, (n, e) in parts.items()},
                     len(nodes), float(edges["length_m"].sum()) / 1000)
    # the nodes' mean latitude gives one metres-per-degree scale for the whole network (the API's Graph.ref_lat)
    info["ref_lat"] = float(nodes["lat"].mean())
    _write_json(info, _path(out, "network.json"))
    return info


# One network of several states.

def write_state(out, state: str, nodes: pd.DataFrame, edges: pd.DataFrame, restrictions: pd.DataFrame, source=None,
                res=TILE_RES) -> dict:
    """Store a state's roads (build_graph with whole=True) until join. Returns state.json's content, which is written
    last, so a state that has it is complete."""
    edges = _numbered(edges)
    where, rows = _rows_by_tile(nodes, edges, res)
    blocks, size = [[]], 0
    for row in rows:
        if size >= BLOCK_EDGES:
            blocks.append([])
            size = 0
        blocks[-1].append(row)
        size += len(row[2])
    all_nodes = pa.Table.from_pandas(nodes.reset_index(drop=True), preserve_index=False)
    all_edges = pa.Table.from_pandas(edges, preserve_index=False)
    files = {}
    for k, block in enumerate(blocks):
        for kind, table, column in (("nodes", all_nodes, 1), ("edges", all_edges, 2)):
            tile = np.repeat([row[0] for row in block], [len(row[column]) for row in block])
            taken = np.concatenate([row[column] for row in block])
            part = table.take(taken).append_column("tile", pa.array(tile, pa.string()))
            if kind == "nodes":                                      # so that join counts every node once
                part = part.append_column("far", pa.array(where[taken] != tile))
            files[_path(out, "states", state, f"{k:04d}-{kind}.parquet")] = part
    folder = _path(out, "states", state)
    _write_parquets(files)
    at = _positions(nodes["node"].to_numpy(), restrictions["via"].to_numpy(np.int64)) if len(restrictions) else np.array([], int)
    _write_parquet(restrictions.assign(tile=where[at].astype(str), island=nodes["island"].to_numpy()[at]), _path(folder, "restrictions.parquet"))
    _write_parquet(pd.DataFrame({"nodes": np.bincount(nodes["island"])}), _path(folder, "islands.parquet"))
    info = {"state": state, "source": source, "tile_res": res, "blocks": [[row[0] for row in block] for block in blocks],
            "graph": {"nodes": len(nodes), "edges": len(edges), "km": round(float(edges["length_m"].sum()) / 1000, 1)},
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _write_json(info, _path(folder, "state.json"))
    _remove_others(folder, {"state.json", "restrictions.parquet", "islands.parquet", *(f.rsplit("/", 1)[-1] for f in files)})
    return info


def _main_island(out, info: dict, shared: set) -> dict:
    """{state: for each of its islands, whether it belongs to the largest island of all the states together}. Islands of
    two states are one where they have a node in common, and such a node is in a tile that both states have."""
    sizes = [_read_parquet(_path(out, "states", state, "islands.parquet"))["nodes"].to_numpy() for state in info]
    first = np.cumsum([0, *map(len, sizes)])
    files = [(i, _path(out, "states", state, f"{k:04d}-nodes.parquet"), sorted(shared.intersection(block)))
             for i, state in enumerate(info) for k, block in enumerate(info[state]["blocks"]) if shared.intersection(block)]
    read = lambda file: _read_parquet(file[1], ["node", "island"], [("tile", "in", file[2])])
    with ThreadPoolExecutor(WRITERS) as ex:
        tables = list(ex.map(read, files))
    node = np.concatenate([np.array([], np.int64), *(t["node"].to_numpy() for t in tables)])
    island = np.concatenate([np.array([], np.int64), *(first[i] + t["island"].to_numpy() for (i, _, _), t in zip(files, tables))])
    order = np.argsort(node, kind="stable")
    node, island = node[order], island[order]
    same = node[1:] == node[:-1]
    joined = islands(island[1:][same], island[:-1][same], first[-1])
    main = joined == np.bincount(joined, weights=np.concatenate(sizes)).argmax()
    return {state: main[first[i]:first[i + 1]] for i, state in enumerate(info)}


def _merge(parts: list) -> tuple[pa.Table, pa.Table]:
    """(nodes, edges) of a tile from those of the states that have roads in it, each node and road once."""
    if len(parts) == 1:
        return parts[0]
    # permissive: where a state has nothing mapped in a column (no bike path at all), its type is missing too
    nodes, edges = (pa.concat_tables(tables, promote_options="permissive") for tables in zip(*parts))
    first = np.sort(np.unique(nodes["node"].to_numpy(), return_index=True)[1])
    road = ["way_id", "u", "v"]                                      # a way can pass between two nodes more than once
    keys = [pd.DataFrame({name: e[name].to_numpy() for name in road}) for _, e in parts]
    again = pd.concat([key.assign(nth=key.groupby(road).cumcount()) for key in keys]).duplicated().to_numpy()
    return nodes.take(first), edges.filter(pa.array(~again))


def join(out, network: str, states, regions=(), name=None) -> dict:
    """Make one network of these states, stored by write_state: where two of them meet their roads are put together, and only
    the largest island of the whole is kept. Edges are numbered state by state. Returns network.json's content."""
    info = {state: _read_json(_path(out, "states", state, "state.json")) for state in sorted(states)}
    res = {one["tile_res"] for one in info.values()}
    assert len(res) == 1, f"the states have tiles of different sizes: {res}"
    block_of = {state: {tile: k for k, block in enumerate(one["blocks"]) for tile in block} for state, one in info.items()}
    holders = {}                                                     # tile -> the states with roads in it
    for state, tiles in block_of.items():
        for tile in tiles:
            holders.setdefault(tile, []).append(state)
    main = _main_island(out, info, {tile for tile, found in holders.items() if len(found) > 1})
    number = {state: i << 32 for i, state in enumerate(info)}        # a state has far fewer than 2**32 edges

    @lru_cache(maxsize=BLOCKS_KEPT)
    def block(state, k):
        """{tile: (nodes, edges)} of one of the state's files, without the small islands."""
        found = []
        for kind in ("nodes", "edges"):
            table = _read_parquet(_path(out, "states", state, f"{k:04d}-{kind}.parquet"))
            table = table.filter(pa.array(main[state][table["island"].to_numpy()])).drop_columns(["island"])
            if kind == "edges":
                table = table.set_column(table.schema.get_field_index("edge"), "edge", pa.array(number[state] + table["edge"].to_numpy()))
            tile = table["tile"].to_numpy(zero_copy_only=False)
            start = np.flatnonzero(np.r_[True, tile[1:] != tile[:-1]]) if len(tile) else []
            rows = table.drop_columns(["tile"])
            found.append({tile[a]: rows.slice(a, b - a) for a, b in zip(start, [*start[1:], len(tile)])})
        nodes, edges = found
        return {tile: (nodes[tile], edges.get(tile, rows.slice(0, 0))) for tile in nodes}

    tiles, count, km = {}, 0, 0.0
    for state, one in info.items():
        for names in one["blocks"]:
            files = {}
            for tile in names:
                if holders[tile][0] != state:                        # written with the first of its states
                    continue
                parts = [found[tile] for found in (block(s, block_of[s][tile]) for s in holders[tile]) if tile in found]
                if not parts:                                        # nothing but small islands
                    continue
                n, e = _merge(parts)
                count += n.num_rows - pc.sum(n["far"]).as_py()
                km += (pc.sum(e["length_m"]).as_py() or 0) / 1000
                tiles[tile] = n.num_rows, e.num_rows
                files[_path(out, "graph", tile, "nodes.parquet")] = n.drop_columns(["far"])
                files[_path(out, "graph", tile, "edges.parquet")] = e
            _write_parquets(files)
    _remove_others(_path(out, "graph"), set(tiles))
    rules = []
    for state in info:
        table = _read_parquet(_path(out, "states", state, "restrictions.parquet"))
        rules.append(table.filter(pa.array(main[state][table["island"].to_numpy()], pa.bool_())).drop_columns(["island"]).to_pandas())
    rules = pd.concat(rules, ignore_index=True)
    rules = rules[~rules.assign(via_ways=rules["via_ways"].map(tuple)).duplicated()].sort_values(["tile", "via"], kind="stable")
    _write_parquet(rules.reset_index(drop=True), _path(out, "restrictions.parquet"))
    sources = [one["source"] for one in info.values()]
    made = _describe(network, name, res.pop(), regions, sources if len(sources) > 1 else sources[0], tiles, count, km)
    _write_json(made, _path(out, "network.json"))
    return made


def road_cells(out, workers=16) -> list:
    """Every resolution-10 cell under the network's roads, unique and sorted; prepare --network crops these.
    Reads only the edges' cells column, a few tiles at a time."""
    info = _read_json(_path(out, "network.json"))
    fs, _ = _fs(out)

    def tile_cells(tile):
        with fs.open(_fs(_path(out, "graph", tile, "edges.parquet"))[1], "rb") as f:
            return pc.unique(pc.list_flatten(pq.read_table(f, columns=["cells"]).column("cells")))

    with ThreadPoolExecutor(workers) as ex:
        parts = list(ex.map(tile_cells, sorted(info["tiles"])))
    return sorted(set().union(*(part.to_pylist() for part in parts)))


def _by_tile(table: pa.Table, res) -> dict:
    """{tile: its rows} of a table of cells (column h3_index)."""
    code, tiles = pd.factorize(cell_tiles(table["h3_index"].to_pylist(), res), sort=True)
    table = table.take(np.argsort(code, kind="stable"))
    end = np.cumsum(np.bincount(code, minlength=len(tiles)))
    return {tile: table.slice(a, b - a) for tile, a, b in zip(tiles, [0, *end[:-1]], end)}


def _each_cell_once(parts: list) -> pa.Table:
    if len(parts) == 1:
        return parts[0]
    table = pa.concat_tables(parts, promote_options="permissive")
    return table.take(np.sort(np.unique(table["h3_index"].to_numpy(zero_copy_only=False), return_index=True)[1]))


def sync(out, region_dirs, model=None, serves=None) -> dict:
    """Write the cells with an aerial tile and the scores of these region folders per tile, and list the regions in
    network.json, which makes the API route them on the network. This replaces what an earlier sync wrote, so pass every
    region with cells here. model: only the scores of that run. serves: the regions to list, if not the folders' own
    (one for the whole country, say). Returns network.json's content.

    One region is in memory at a time. A tile on a border has cells of two regions: it waits for the last of them."""
    assert region_dirs, "give at least one region"
    info = _read_json(_path(out, "network.json"))
    folders = {str(folder).rstrip("/").rsplit("/", 1)[-1]: str(folder) for folder in region_dirs}
    cells = lambda folder: _read_parquet(_path(folder, "cells.parquet"), ["h3_index"], [("tile_ok", "=", True)])
    to_come, runs = Counter(), {}
    for name, folder in folders.items():
        found = set(cell_tiles(cells(folder)["h3_index"].to_pylist(), info["tile_res"]))
        assert found & set(info["tiles"]), f"{name} is not on this network"
        to_come.update(found)
        fs, p = _fs(_path(folder, "scores"))
        runs[name] = sorted(run for f in fs.glob(p + "/*.parquet") if (run := Path(f).stem) == (model or run))
        assert runs[name] or not model, f"{name} has no scores of {model}"
    waiting, written = {}, {"cells": {}} | {f"scores/{run}": {} for run in sorted(set().union(*runs.values()))}
    for name, folder in folders.items():
        tables = {"cells": cells(folder)} | {f"scores/{run}": _read_parquet(_path(folder, "scores", f"{run}.parquet")) for run in runs[name]}
        here = set()
        for kind, table in tables.items():
            for tile, rows in _by_tile(table, info["tile_res"]).items():
                waiting.setdefault(tile, {}).setdefault(kind, []).append(rows)
                here.add(tile)
        to_come.subtract(here)
        files = {}
        for tile in [tile for tile in here if to_come[tile] <= 0]:
            for kind, parts in waiting.pop(tile).items():
                files[_path(out, kind, f"{tile}.parquet")] = table = _each_cell_once(parts)
                written[kind][tile] = table.num_rows
        _write_parquets(files)
        print(f"{name}: {tables['cells'].num_rows:,} cells, scores of {', '.join(runs[name]) or 'no model'}; {len(files):,} files", flush=True)
    _remove_others(_path(out, "scores"), set().union(*runs.values()))
    for kind, tiles in written.items():
        _remove_others(_path(out, kind), {f"{tile}.parquet" for tile in tiles})
    scores = {kind.split("/")[1]: tiles for kind, tiles in written.items() if kind != "cells"}
    info.pop("baselines", None)                                      # written until 2026-12-28 and read by nothing
    info.update(regions=sorted(serves or folders), cells=sum(written["cells"].values()),
                scores={run: sum(tiles.values()) for run, tiles in scores.items()}, cell_tiles=sorted(written["cells"]),
                score_tiles={run: sorted(tiles) for run, tiles in scores.items()},
                synced_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    _write_json(info, _path(out, "network.json"))
    return info


def from_region(region_dir, out, network: str, name=None, res=TILE_RES) -> dict:
    """A network made of one region-builder region, with its graph, cells and scores unchanged. Used for tests and checks."""
    region_dir = Path(region_dir)
    info = json.loads((region_dir / "region.json").read_text())
    read = lambda rel: pd.read_parquet(region_dir / rel)
    write_graph(out, network, read("graph/nodes.parquet"), read("graph/edges.parquet"), read("graph/restrictions.parquet"),
                name=name or info.get("name"), source=f"region {info['region']}", res=res)
    return sync(out, [region_dir])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    one = sub.add_parser("from-region", help="a network made of one region folder (graph, cells, scores)")
    one.add_argument("--region-dir", required=True)
    one.add_argument("--out", required=True)
    one.add_argument("--network", required=True)
    one.add_argument("--name")
    one.add_argument("--res", type=int, default=TILE_RES, help="H3 resolution of the tiles (the tests use 7: smaller files)")
    both = sub.add_parser("sync", help="the cells and scores of the regions a network serves")
    both.add_argument("--out", required=True, help="the network's folder")
    both.add_argument("--region-dir", action="append", required=True, help="a region folder; repeat for each region")
    both.add_argument("--model", help="only the scores of this model run")
    a = ap.parse_args()
    if a.command == "from-region":
        meta = from_region(a.region_dir, a.out, a.network, a.name, a.res)
    else:
        meta = sync(a.out, a.region_dir, a.model)
    print(f"{meta['network']}: {len(meta['tiles'])} tiles, {meta['graph']['nodes']:,} nodes, {meta['graph']['edges']:,} edges; "
          f"regions {meta['regions']}, {meta['cells']:,} cells with a tile, scores {meta['scores']} -> {a.out}")


if __name__ == "__main__":
    main()
