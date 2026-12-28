"""Scores a bulk-built region on a GPU, straight from its tile packs, without the online service.

  python batch_score.py REGION [--full] [--part-cells N]

Reads gs://<GREENPATH_BUCKET>/regions/<REGION>/cells.parquet and writes scores/<model_run_id>.parquet there, in the
layout region-builder's score writes, so network-sync reads it unchanged. Cells without tile_offset (one file per
tile) work too. The model runs in half precision unless --full: the same scores to within 0.01, about twice as fast.

Finished work is saved under score_parts/ every N cells, so a run that is cut off (a Spot machine taken back, a task
timeout) carries on where it stopped when started again. The parts are removed once the scores file is written.
"""
import argparse
import hashlib
import io
import os
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

os.environ["NO_CELL_INDEX"] = "1"               # before scorer is imported: it only lends us the model

import pandas as pd
import torch

import scorer

PACKS_AHEAD = 4                                 # packs downloading while the GPU works
PART_CELLS = 50_000                             # about two minutes on an L4: what a cut-off run can lose
BATCH = scorer.BATCH_SIZE


def groups(cells):
    """[(cells of one object, how to get their image bytes)]: a pack is read once, loose tiles in small lists."""
    if "tile_offset" in cells.columns:
        return [(part, True) for _, part in cells.groupby("tile_path", sort=True)]
    return [(cells.iloc[i:i + 1000], False) for i in range(0, len(cells), 1000)]


def split(packs, size):
    """The groups, in their fixed order, as runs of at least size cells (the last run may be smaller)."""
    runs, run, n = [], [], 0
    for group in packs:
        run.append(group)
        n += len(group[0])
        if n >= size:
            runs.append(run)
            run, n = [], 0
    return runs + [run] if run else runs


def part_name(number, run):
    """Named after its input as well, so a saved part is never used again once the cells or their tiles have changed."""
    key = hashlib.sha1()
    for part, _ in run:
        columns = [c for c in ("h3_index", "tile_path", "tile_offset", "tile_length") if c in part.columns]
        key.update(pd.util.hash_pandas_object(part[columns], index=False).values.tobytes())
    return f"{number:05d}-{key.hexdigest()[:16]}.parquet"


def fetch(part, packed, root):
    if not packed:
        paths = [f"{root}/{p}" for p in part.tile_path]
        data = scorer.FS.cat(paths)
        return [data[p] for p in paths]
    path = f"{root}/{part.tile_path.iloc[0]}"
    data = scorer.FS.cat([path])[path]
    return [data[o:o + n] for o, n in zip(part.tile_offset, part.tile_length)]


def tiles(run, root, downloads):
    """The image bytes of a run, one tile at a time, while the next packs are already downloading."""
    waiting = deque()
    for group in run:
        waiting.append(downloads.submit(fetch, *group, root))
        if len(waiting) > PACKS_AHEAD:
            yield from waiting.popleft().result()
    while waiting:
        yield from waiting.popleft().result()


def batches(images):
    """Decoded batches. The next batch is already decoding on the CPUs while the caller runs the model on this one."""
    ready, decoding = [], []
    for data in images:
        decoding.append(scorer.DECODE_POOL.submit(scorer.decode, data))
        if len(decoding) == BATCH:
            if ready:
                yield torch.stack([f.result() for f in ready])
            ready, decoding = decoding, []
    for batch in (ready, decoding):
        if batch:
            yield torch.stack([f.result() for f in batch])


@torch.inference_mode()
def run_model(batch, half):
    x = scorer.model_input(batch)
    with torch.autocast(scorer.DEVICE, dtype=torch.float16, enabled=half and scorer.DEVICE == "cuda"):
        output = scorer.MODEL(x)
    output = output.float().cpu().numpy()
    return scorer.fusion.fuse(output, scorer.FUSION) if scorer.FUSION else output


def score_run(run, root, half, downloads):
    rows = [row for batch in batches(tiles(run, root, downloads)) for row in run_model(batch, half).tolist()]
    table = pd.DataFrame(rows, columns=scorer.TARGETS).round(4).astype("float32")
    table.insert(0, "h3_index", [i for part, _ in run for i in part.h3_index])
    return table


def score_table(cells, root, half, parts_dir=None, part_cells=PART_CELLS):
    """h3_index and the 15 scores (float32, 4 decimals as the service returns them) of every usable cell. With
    parts_dir, each run of cells is saved there, and one saved by an earlier attempt is read back, not scored again."""
    runs = split(groups(cells[cells.tile_ok]), part_cells)
    saved = {p.rsplit("/", 1)[-1] for p in scorer.FS.glob(f"{parts_dir}/*.parquet")} if parts_dir else set()
    tables, reused = [], 0
    with ThreadPoolExecutor(PACKS_AHEAD) as downloads:
        for number, run in enumerate(runs, 1):
            name = part_name(number, run) if parts_dir else None
            if name in saved:
                path = f"{parts_dir}/{name}"
                tables.append(pd.read_parquet(io.BytesIO(scorer.FS.cat([path])[path])))
                reused += 1
                continue
            started = time.time()
            table = score_run(run, root, half, downloads)
            if parts_dir:
                buffer = io.BytesIO()
                table.to_parquet(buffer, index=False)
                scorer.FS.pipe(f"{parts_dir}/{name}", buffer.getvalue())
            took = time.time() - started
            print(f"part {number}/{len(runs)}: {len(table):,} cells in {took:.0f} s ({len(table) / took:.0f}/s)", flush=True)
            tables.append(table)
    if reused:
        print(f"{reused} of {len(runs)} parts were saved by an earlier attempt", flush=True)
    return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=["h3_index", *scorer.TARGETS])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("region")
    p.add_argument("--full", action="store_true", help="full precision, as the online service scores")
    p.add_argument("--part-cells", type=int, default=PART_CELLS, help="save finished work about every this many cells")
    a = p.parse_args()
    if scorer.DEVICE != "cuda":                 # a machine whose GPU driver failed would otherwise run for days
        sys.exit("torch sees no GPU")
    started = time.time()
    folder = f"{scorer.BUCKET}/regions/{a.region}"
    with scorer.FS.open(f"{folder}/cells.parquet", "rb") as f:
        cells = pd.read_parquet(f)
    parts_dir = f"{folder}/score_parts/{scorer.RUN_ID}{'-full' if a.full else ''}"
    table = score_table(cells, scorer.BUCKET, not a.full, parts_dir, a.part_cells)
    with scorer.FS.open(f"{folder}/scores/{scorer.RUN_ID}.parquet", "wb") as f:
        table.to_parquet(f, index=False)
    scorer.FS.invalidate_cache()
    saved = scorer.FS.glob(f"{parts_dir}/*.parquet")
    if saved:
        scorer.FS.rm(saved)
    took = time.time() - started
    print(f"{a.region}: {len(table):,} cells scored by {scorer.RUN_ID} in {took:.0f} s ({len(table) / took:.0f}/s)", flush=True)


if __name__ == "__main__":
    main()
