# A road network cut into tiles, so the API reads only the part of a state a ride needs (api-service/api/network.py reads
# it). Tiles are H3 cells of resolution 6 (about 36 km2). Everything is written under one folder, local or gs://:
#
#   network.json                          name, tile resolution, the tiles with their counts, the regions it serves, source,
#                                         ref_lat (the latitude every part of the network converts degrees to metres at),
#                                         cell_tiles (the tiles with cells) and score_tiles (per model, the tiles with
#                                         scores): the API does not look for the files of the other tiles
#   graph/<tile>/nodes.parquet            node (network-wide number), lon, lat, signal
#   graph/<tile>/edges.parquet            edge (network-wide number), u, v (node numbers), length_m, highway, cells, coords,
#                                         way_id, maxspeed_mph, lit, surface, bike, oneway: the columns of build_graph.py
#   restrictions.parquet                  from_way, via (node number), to_way, kind: the whole network's turn restrictions
#   cells/<tile>.parquet                  h3_index of the cells with an aerial tile (the only ones the Model Service can score)
#   scores/<model_run_id>/<tile>.parquet  h3_index + the 15 scores, computed in advance
#   baselines/sample.parquet              h3_index of 2,000 scored cells drawn once (the API no longer reads it: it measures
#                                         against the model's own yardstick, docs/routing/baseline-experiment.md)
#   baselines/<model_run_id>.parquet      h3_index + that model's 15 scores of the sample (not read by the API either)
#
# An edge is stored in the tile of its u node, and a tile's nodes are its own nodes plus the far ends of its edges, so any
# set of tiles joins into one graph by the node numbers. A cell (H3 resolution 10) belongs to the tile of its parent.
#
# The graph comes from one OSM file (region-builder's network-build) or from one region's graph (from-region, for tests and
# checks). The cells and scores come from the regions the network serves (sync, region-builder's network-sync); sync also
# lists those regions in network.json, which is what makes the API route them on the network. A region can be the whole
# state: region-builder's prepare --network crops every cell under the network's roads (road_cells).
#
#   python tiles.py from-region --region-dir <regions>/city_ma_greater_boston --out <networks>/us_ma --network us_ma
#   python tiles.py sync --out <networks>/us_ma --region-dir <regions>/city_ma_greater_boston [--region-dir ...]
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import fsspec
import h3
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

TILE_RES = 6
SAMPLE_SIZE = 2000        # baseline cells: 2,000 give the colours of the whole region (docs/routing/baseline-experiment.md)
WRITERS = 16              # files written at once: on gs:// a file is a request, and one at a time a state's 10,000 took an hour
TRIES = 3                 # a file that fails is written again (after 5 s, then 10 s) before the error is raised
GS_TIMEOUT = (300, 60)    # seconds a request to gs:// may take in all, and may wait for an answer: a request on a connection
                          # the network dropped fails instead of waiting for ever (it once stopped a sync for hours)


def node_tiles(lat, lon, res=TILE_RES) -> np.ndarray:
    """The tile of every node."""
    return np.array([h3.latlng_to_cell(y, x, res) for y, x in zip(lat, lon)], dtype=object)


def cell_tiles(cells, res=TILE_RES) -> np.ndarray:
    """The tile of every H3 cell: its parent at the tile resolution."""
    return np.array([h3.cell_to_parent(c, res) for c in cells], dtype=object)


def split(nodes: pd.DataFrame, edges: pd.DataFrame, res=TILE_RES) -> dict:
    """{tile: (nodes, edges)} as pyarrow Tables with network-wide numbers in the columns node, edge, u and v. nodes.node
    must be 0..N-1. Every tile has the same columns and types (taken from the whole graph), so tiles join into one table."""
    assert (nodes["node"].to_numpy() == np.arange(len(nodes))).all(), "nodes must be numbered 0..N-1 in order"
    edges = edges.reset_index(drop=True)
    if "edge" not in edges:
        edges = edges.assign(edge=np.arange(len(edges), dtype=np.int64))[["edge", *edges.columns]]
    where = node_tiles(nodes["lat"].to_numpy(), nodes["lon"].to_numpy(), res)
    node_groups = pd.DataFrame({"tile": where}).groupby("tile").indices                 # {tile: positions}, in one pass
    edge_groups = pd.DataFrame({"tile": where[edges["u"].to_numpy()]}).groupby("tile").indices
    all_nodes = pa.Table.from_pandas(nodes.reset_index(drop=True), preserve_index=False)
    all_edges = pa.Table.from_pandas(edges, preserve_index=False)
    v = edges["v"].to_numpy()
    out = {}
    for tile in sorted(node_groups):
        own = edge_groups.get(tile, np.array([], dtype=np.int64))
        ids = np.union1d(node_groups[tile], v[own])
        out[tile] = (all_nodes.take(ids), all_edges.take(np.sort(own)))
    return out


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


def write_graph(out, network: str, nodes: pd.DataFrame, edges: pd.DataFrame, restrictions: pd.DataFrame, regions=(),
                name=None, source=None, res=TILE_RES) -> dict:
    """Write the graph tiles, the restrictions and network.json (tiles of an earlier graph are removed). Returns
    network.json's content. A new graph numbers nodes and edges anew: the API must start again to read it."""
    parts = split(nodes, edges, res)
    _write_parquets({_path(out, "graph", tile, name): table for tile, (n, e) in parts.items()
                     for name, table in (("nodes.parquet", n), ("edges.parquet", e))})
    _remove_others(_path(out, "graph"), set(parts))
    _write_parquet(restrictions, _path(out, "restrictions.parquet"))
    info = {"network": network, "name": name or network, "tile_res": res, "regions": sorted(regions), "source": source,
            # one metres-per-degree scale for every part of the network (the API's Graph.ref_lat): the nodes' mean latitude
            "ref_lat": float(nodes["lat"].mean()),
            "graph": {"nodes": len(nodes), "edges": len(edges), "km": round(float(edges["length_m"].sum()) / 1000, 1)},
            "tiles": {tile: {"nodes": n.num_rows, "edges": e.num_rows} for tile, (n, e) in parts.items()},
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _write_json(info, _path(out, "network.json"))
    return info


def write_cells(out, cells: pd.DataFrame, res=TILE_RES) -> dict:
    """cells: h3_index and tile_ok (region-builder's cells.parquet). Writes the cells with an aerial tile, per tile, in place
    of the ones written before. Returns {tile: cells}."""
    ok = cells.loc[cells["tile_ok"].astype(bool), ["h3_index"]].drop_duplicates("h3_index").reset_index(drop=True)
    groups = pd.DataFrame({"tile": cell_tiles(ok["h3_index"], res)}).groupby("tile").indices
    _write_parquets({_path(out, "cells", f"{tile}.parquet"): ok.iloc[np.sort(rows)].reset_index(drop=True)
                     for tile, rows in groups.items()})
    _remove_others(_path(out, "cells"), {f"{tile}.parquet" for tile in groups})
    return {tile: len(rows) for tile, rows in sorted(groups.items())}


def write_scores(out, model_run_id: str, scores: pd.DataFrame, res=TILE_RES) -> dict:
    """scores: h3_index + the scores (region-builder's scores/<model_run_id>.parquet). Writes them per tile, in place of the
    ones written before for this model. Returns {tile: cells}."""
    scores = scores.drop_duplicates("h3_index").reset_index(drop=True)
    groups = pd.DataFrame({"tile": cell_tiles(scores["h3_index"], res)}).groupby("tile").indices
    _write_parquets({_path(out, "scores", model_run_id, f"{tile}.parquet"): scores.iloc[np.sort(rows)].reset_index(drop=True)
                     for tile, rows in groups.items()})
    _remove_others(_path(out, "scores", model_run_id), {f"{tile}.parquet" for tile in groups})
    return {tile: len(rows) for tile, rows in sorted(groups.items())}


def write_baselines(out, scores: dict, n=SAMPLE_SIZE, seed=0, resample=False) -> dict:
    """scores: {model_run_id: DataFrame of h3_index + scores}. The sample is drawn once (fixed seed, from the cells some
    model scored) and kept, so every model is measured on the same cells, unless resample. Writes each model's scores
    of it, for the models that scored all of it. Returns {model_run_id: cells}."""
    sample_path = _path(out, "baselines", "sample.parquet")
    fs, p = _fs(sample_path)
    if fs.exists(p) and not resample:
        sample = pd.read_parquet(sample_path)["h3_index"].tolist()
    else:
        pool = sorted(set().union(*(set(df["h3_index"]) for df in scores.values())))
        sample = sorted(np.random.default_rng(seed).choice(pool, min(n, len(pool)), replace=False).tolist()) if pool else []
        _write_parquet(pd.DataFrame({"h3_index": pd.Series(sample, dtype=object)}), sample_path)
    written = {}
    for run, df in sorted(scores.items()):
        rows = df.drop_duplicates("h3_index").set_index("h3_index").reindex(sample)
        if sample and rows.notna().all(axis=None):
            _write_parquet(rows.reset_index(), _path(out, "baselines", f"{run}.parquet"))
            written[run] = len(rows)
    return written


def road_cells(out, workers=16) -> list:
    """Every cell (H3 resolution 10) under the network's roads, once each and sorted: the cells column of the edges of all
    its tiles (region-builder's prepare --network crops these). Reads only that column, a few tiles at a time."""
    info = _read_json(_path(out, "network.json"))
    fs, _ = _fs(out)

    def tile_cells(tile):
        with fs.open(_fs(_path(out, "graph", tile, "edges.parquet"))[1], "rb") as f:
            return pc.unique(pc.list_flatten(pq.read_table(f, columns=["cells"]).column("cells")))

    with ThreadPoolExecutor(workers) as ex:
        parts = list(ex.map(tile_cells, sorted(info["tiles"])))
    return sorted(set().union(*(part.to_pylist() for part in parts)))


def sync(out, region_dirs, resample=False) -> dict:
    """The cells and scores of these regions (region-builder's folders, local or gs://) written per tile, and the regions
    listed in network.json: from then on the API routes them on the network. It replaces what an earlier sync wrote, so
    give every region the network serves. The baseline sample stays (resample: draw it again). Returns network.json's
    content."""
    assert region_dirs, "give at least one region"
    info = _read_json(_path(out, "network.json"))
    names, cells, scores = [], [], {}
    for folder in region_dirs:
        names.append(_read_json(_path(folder, "region.json"))["region"])
        cells.append(pd.read_parquet(_path(folder, "cells.parquet"), columns=["h3_index", "tile_ok"]))
        assert set(cell_tiles(cells[-1]["h3_index"], info["tile_res"])) & set(info["tiles"]), f"{names[-1]} is not on this network"
        fs, p = _fs(_path(folder, "scores"))
        for f in sorted(fs.glob(p + "/*.parquet")):
            with fs.open(f, "rb") as data:
                scores.setdefault(Path(f).stem, []).append(pd.read_parquet(data))
    cells_by_tile = write_cells(out, pd.concat(cells, ignore_index=True), info["tile_res"])
    scores = {run: pd.concat(parts, ignore_index=True) for run, parts in scores.items()}
    scores_by_tile = {run: write_scores(out, run, table, info["tile_res"]) for run, table in sorted(scores.items())}
    _remove_others(_path(out, "scores"), set(scores_by_tile))
    baselines = write_baselines(out, scores, resample=resample)
    info.update(regions=sorted(set(names)), cells=sum(cells_by_tile.values()),
                scores={run: sum(tiles.values()) for run, tiles in scores_by_tile.items()}, baselines=baselines,
                cell_tiles=sorted(cells_by_tile), score_tiles={run: sorted(tiles) for run, tiles in scores_by_tile.items()},
                synced_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    _write_json(info, _path(out, "network.json"))
    return info


def from_region(region_dir, out, network: str, name=None, res=TILE_RES) -> dict:
    """A network made of one region built by region-builder: its graph, cells and every scores file, unchanged."""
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
    both.add_argument("--resample", action="store_true", help="draw the baseline sample again")
    a = ap.parse_args()
    if a.command == "from-region":
        meta = from_region(a.region_dir, a.out, a.network, a.name, a.res)
    else:
        meta = sync(a.out, a.region_dir, a.resample)
    print(f"{meta['network']}: {len(meta['tiles'])} tiles, {meta['graph']['nodes']:,} nodes, {meta['graph']['edges']:,} edges; "
          f"regions {meta['regions']}, {meta['cells']:,} cells with a tile, scores {meta['scores']}, baselines {meta['baselines']} -> {a.out}")


if __name__ == "__main__":
    main()
