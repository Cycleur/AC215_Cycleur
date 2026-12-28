"""Bulk building for whole states: the same tiles and scores as cli.py, stored far more cheaply.

  plan    lists the cells under the roads of a state, straight from OpenStreetMap (no road graph needed)
  crop    crops each chunk and writes it as one pack of WebP tiles; finished chunks are skipped
  finish  joins the chunks into cells.parquet
Scoring is model-service/batch_score.py, on a GPU, reading the packs.

GREENPATH_BUCKET should be a bucket of its own, next to the GPU. The online Model Service does not read it, so these
regions add nothing to its memory; they have precomputed scores only, no Live scores.

  python bulk.py plan --region state_ri --state rhode-island [--max-cells 5000]
  python bulk.py crop --region state_ri          (with several Cloud Run or Batch tasks, each takes its own chunks)
  python bulk.py finish --region state_ri
"""
import argparse
import io
import os
import re
import time

import h3
import pandas as pd

import cli
import pack
import roads

c, out = cli.c, cli.out
CROP_WORKERS = 16                               # one vCPU mostly waits for the imagery server: 16 reads at once
PACK_DIR = f"cache/naip_packs/{c.GROUND_M}m_{c.TILE_PX}px"
COLS = cli.COLS + ["tile_offset", "tile_length"]


def plan(region, state, max_cells=None):
    url = f"https://download.geofabrik.de/north-america/us/{state}-latest.osm.pbf"
    started = time.time()
    cells, n_roads = roads.road_cells(c.get_pbf(url), lambda coords: cli.build_graph.cells_along(coords, cli.CONFIG["h3_res"]))
    table = pd.DataFrame([(cell, *h3.cell_to_latlng(cell)) for cell in cells], columns=["h3_index", "lat", "lon"])
    table["chunk"] = [h3.cell_to_parent(cell, cli.CHUNK_RES) for cell in table.h3_index]
    if max_cells:                               # whole chunks, so a trial looks like the real thing
        size = table.groupby("chunk").size().sort_index()
        table = table[table.chunk.isin(size.index[size.cumsum().shift(fill_value=0) < max_cells])]
    table.to_parquet(out(region, "plan.parquet"), index=False)
    print(f"{region}: {n_roads:,} roads, {len(cells):,} cells, {len(table):,} planned in {table.chunk.nunique()} chunks, "
          f"{time.time() - started:.0f} s", flush=True)


def crop_chunk(region, chunk, cells):
    """Crops one chunk into a pack. Returns False when a network problem left it unfinished."""
    tiles = pack.Pack(lambda img: c.black_frac(img) > c.MAX_NODATA)
    # The collector's cropping, with the tiles kept in memory instead of written one by one
    c.write_png, c.read_png, c.cached_tiles = tiles.write, tiles.read, lambda item_id: set()
    c.RUN = [{"area_id": chunk, "bbox": [float(cells.lon.min()), float(cells.lat.min()),
                                         float(cells.lon.max()), float(cells.lat.max())]}]
    items, near = c.find_naip(cells)
    c.crop_tiles(cells, items, near)
    if c.step_status(chunk, "naip") != "complete":
        return False
    data, offsets, lengths = tiles.join(cells.tile_path.where(cells.tile_ok, None))
    path = f"{PACK_DIR}/{region}/{chunk}.pack"
    with c.fs.open(c.gs(path), "wb") as f:
        f.write(data)
    cells["tile_path"] = cells.tile_path.where(~cells.tile_ok, path)
    cells["tile_offset"], cells["tile_length"] = offsets, lengths
    cells[COLS].to_parquet(out(region, f"chunks/{chunk}.parquet"), index=False)   # written last: it marks the chunk done
    return True


def share():
    """(this task's number, how many tasks), as set by Cloud Run jobs or by Google Cloud Batch."""
    env = lambda name, unset: int(os.getenv(f"CLOUD_RUN_{name}") or os.getenv(f"BATCH_{name}") or unset)
    return env("TASK_INDEX", 0), env("TASK_COUNT", 1)


def crop(region):
    table = pd.read_parquet(out(region, "plan.parquet"))
    task, tasks = share()
    mine = sorted(set(table.chunk))[task::tasks]
    done = cli.done_chunks(region)
    todo = [chunk for chunk in mine if chunk not in done]
    c.CROP_WORKERS = CROP_WORKERS
    c.catalog = c.pystac_client.Client.open(c.STAC_URL, modifier=c.planetary_computer.sign_inplace)
    print(f"{region}: task {task + 1}/{tasks} has {len(todo)} of its {len(mine)} chunks to crop", flush=True)
    failed = []
    for i, chunk in enumerate(todo, 1):
        started = time.time()
        cells = table[table.chunk == chunk].reset_index(drop=True).assign(area_id=chunk)
        ok = crop_chunk(region, chunk, cells)
        if not ok:
            failed.append(chunk)
        took = time.time() - started
        print(f"{region}: task {task + 1}/{tasks}, chunk {i}/{len(todo)} {'done' if ok else 'FAILED'}: "
              f"{len(cells):,} cells in {took:.0f} s ({len(cells) / took:.1f}/s)", flush=True)
    assert not failed, f"{len(failed)} chunks failed: run crop again, it only does the missing ones"


def finish(region):
    table = pd.read_parquet(out(region, "plan.parquet"), columns=["h3_index", "chunk"])
    chunks = set(table.chunk)
    missing = chunks - cli.done_chunks(region)
    assert not missing, f"{len(missing)} of {len(chunks)} chunks are not cropped yet: run crop (again)"
    files = [p for p in c.fs.glob(out(region, "chunks/*.parquet")) if p.rsplit("/", 1)[-1][:-8] in chunks]
    cells = pd.concat([pd.read_parquet(io.BytesIO(b)) for b in c.fs.cat(files).values()], ignore_index=True)
    assert cells.h3_index.is_unique and len(cells) == len(table), "the chunks do not match the plan: run plan again"
    cells.to_parquet(out(region, "cells.parquet"), index=False)
    print(f"{region}: {len(cells):,} cells, {int(cells.tile_ok.sum()):,} with a tile", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=["plan", "crop", "finish"])
    p.add_argument("--region", required=True, help="area name: lowercase letters, digits and _")
    p.add_argument("--state", help="plan: the Geofabrik name under north-america/us/, e.g. rhode-island")
    p.add_argument("--max-cells", type=int, help="plan: only the first chunks, up to about this many cells (for trials)")
    a = p.parse_args()
    if not re.fullmatch(r"[a-z0-9_]+", a.region):
        p.error("--region: lowercase letters, digits and _ only")
    if a.step == "plan":
        if not (a.state and re.fullmatch(r"[a-z-]+", a.state)):
            p.error("plan needs --state, e.g. rhode-island")
        plan(a.region, a.state, a.max_cells)
    elif a.step == "crop":
        crop(a.region)
    else:
        finish(a.region)


if __name__ == "__main__":
    main()
