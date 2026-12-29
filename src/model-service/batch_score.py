"""Scores a bulk-built region on a GPU, straight from its tile packs, without the online service.

  python batch_score.py REGION... [--full] [--part-cells N] [--out OUT]

Reads gs://<GREENPATH_BUCKET>/regions/<REGION>/cells.parquet and writes scores/<model_run_id>.parquet there, in the
layout region-builder's score writes, so network-sync reads it unchanged. Cells without tile_offset (one file per
tile) work too. The model runs in half precision unless --full: the same scores to within 0.01, about twice as fast.

A two-head model's own outputs, before w and c mix them into the 15 scores, go to raw/<model_run_id>.parquet beside
them. With those, new w and c only need fusion.fuse again, not the GPU.

Finished work is saved under score_parts/ every N cells, so a run that is cut off (a Spot machine taken back, a task
timeout) carries on where it stopped when started again. The parts are removed once the scores file is written.

With several regions each Cloud Run task takes one of them: a job with a task per region and --parallelism 6 works
through them on six GPUs. Name the largest first, so that no card is left with a large one at the end.
"""
import argparse
import hashlib
import io
import os
import sys
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import islice
from multiprocessing import get_context

os.environ["NO_CELL_INDEX"] = "1"               # before scorer is imported: it only lends us the model

import numpy as np
import pandas as pd
import torch

import scorer

PACKS_AHEAD = 4                                 # packs downloading while the GPU works
PART_CELLS = 50_000                             # under a minute on an L4: what a cut-off run can lose
BATCH = scorer.BATCH_SIZE
DECODERS = int(os.environ.get("TORCH_THREADS") or os.cpu_count())   # decoding processes, one per CPU
DECODE_TILES = 64                               # tiles one of them takes at a time
BATCHES_AHEAD = 4                               # batches in their hands while the GPU works
RAW = scorer.CONFIG["targets"] if scorer.FUSION else []     # a two-head model's outputs: street__..., aerial__...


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


def decoding_processes():
    """Processes, not threads: threads share one interpreter and kept an L4 waiting half of the time (590 cells a second,
    1,110 with processes). They are forked from this one, so they have the model's preprocessing, and never use the GPU."""
    pool = ProcessPoolExecutor(DECODERS, get_context("fork"), torch.set_num_threads, (1,))
    pool.submit(int).result()                   # starts them all, before any download runs
    return pool


def decode(images):
    return np.stack([scorer.decode(data).numpy() for data in images])


def batches(images, decoders):
    """Decoded batches, in order. The next ones are already decoding while the caller runs the model on this one."""
    ready = lambda jobs: torch.from_numpy(np.concatenate([job.result() for job in jobs]))
    waiting = deque()
    while batch := list(islice(images, BATCH)):
        waiting.append([decoders.submit(decode, batch[i:i + DECODE_TILES]) for i in range(0, len(batch), DECODE_TILES)])
        if len(waiting) > BATCHES_AHEAD:
            yield ready(waiting.popleft())
    while waiting:
        yield ready(waiting.popleft())


@torch.inference_mode()
def run_model(batch, half):
    """The model's outputs as they are: 15 scores, or a two-head model's 15 street and 14 aerial outputs."""
    x = scorer.model_input(batch)
    with torch.autocast(scorer.DEVICE, dtype=torch.float16, enabled=half and scorer.DEVICE == "cuda"):
        output = scorer.MODEL(x)
    return output.float().cpu().numpy()


def rounded(values, columns):
    return pd.DataFrame(np.asarray(values, dtype="float64"), columns=columns).round(4).astype("float32")


def score_run(run, root, half, downloads, decoders):
    output = np.concatenate([run_model(batch, half) for batch in batches(tiles(run, root, downloads), decoders)])
    h3_index = pd.DataFrame({"h3_index": [i for part, _ in run for i in part.h3_index]})
    if not scorer.FUSION:
        return pd.concat([h3_index, rounded(output, scorer.TARGETS)], axis=1)
    scores = scorer.fusion.fuse(output, scorer.FUSION)
    return pd.concat([h3_index, rounded(scores, scorer.TARGETS), rounded(output, RAW)], axis=1)


def score_table(cells, root, half, parts_dir=None, part_cells=PART_CELLS):
    """h3_index, the 15 scores (float32, 4 decimals as the service returns them) and the RAW outputs of every usable cell.
    With parts_dir, each run of cells is saved there, and one saved by an earlier attempt is read back, not scored again."""
    runs = split(groups(cells[cells.tile_ok]), part_cells)
    saved = {p.rsplit("/", 1)[-1] for p in scorer.FS.glob(f"{parts_dir}/*.parquet")} if parts_dir else set()
    tables, reused = [], 0
    with decoding_processes() as decoders, ThreadPoolExecutor(PACKS_AHEAD) as downloads:
        for number, run in enumerate(runs, 1):
            name = part_name(number, run) if parts_dir else None
            if name in saved:
                path = f"{parts_dir}/{name}"
                tables.append(pd.read_parquet(io.BytesIO(scorer.FS.cat([path])[path])))
                reused += 1
                continue
            started = time.time()
            table = score_run(run, root, half, downloads, decoders)
            if parts_dir:
                buffer = io.BytesIO()
                table.to_parquet(buffer, index=False)
                scorer.FS.pipe(f"{parts_dir}/{name}", buffer.getvalue())
            took = time.time() - started
            print(f"part {number}/{len(runs)}: {len(table):,} cells in {took:.0f} s ({len(table) / took:.0f}/s)", flush=True)
            tables.append(table)
    if reused:
        print(f"{reused} of {len(runs)} parts were saved by an earlier attempt", flush=True)
    return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=["h3_index", *scorer.TARGETS, *RAW])


def save(table, out):
    """The two files of a region. raw/ comes first, so that a region with a scores file is a finished one."""
    for folder, columns in (("raw", RAW), ("scores", scorer.TARGETS)):
        if columns:
            with scorer.FS.open(f"{out}/{folder}/{scorer.RUN_ID}.parquet", "wb") as f:
                table[["h3_index", *columns]].to_parquet(f, index=False)


def pick(regions, env=os.environ):
    """The region of this Cloud Run task; the only one when there is just one."""
    task, tasks = int(env.get("CLOUD_RUN_TASK_INDEX", 0)), int(env.get("CLOUD_RUN_TASK_COUNT", 1))
    if len(regions) != tasks:                   # otherwise some regions would be left out without a word
        sys.exit(f"{len(regions)} regions for {tasks} task(s): run the job with one task per region")
    return regions[task]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("regions", nargs="+", metavar="REGION")
    p.add_argument("--full", action="store_true", help="full precision, as the online service scores")
    p.add_argument("--part-cells", type=int, default=PART_CELLS, help="save finished work about every this many cells")
    p.add_argument("--out", help="write to OUT/<region> (OUT is bucket/path) instead of the region's folder, for a trial")
    a = p.parse_args()
    if scorer.DEVICE != "cuda":                 # a machine whose GPU driver failed would otherwise run for days
        sys.exit("torch sees no GPU")
    started, region = time.time(), pick(a.regions)
    folder = f"{scorer.BUCKET}/regions/{region}"
    with scorer.FS.open(f"{folder}/cells.parquet", "rb") as f:
        cells = pd.read_parquet(f)
    out = f"{a.out}/{region}" if a.out else folder
    # -raw: a part saved before the raw outputs were kept has too few columns to carry on from
    parts_dir = f"{out}/score_parts/{scorer.RUN_ID}{'-full' if a.full else ''}{'-raw' if RAW else ''}"
    table = score_table(cells, scorer.BUCKET, not a.full, parts_dir, a.part_cells)
    save(table, out)
    scorer.FS.invalidate_cache()
    saved = scorer.FS.glob(f"{parts_dir}/*.parquet")
    if saved:
        scorer.FS.rm(saved)
    took = time.time() - started
    print(f"{region}: {len(table):,} cells scored by {scorer.RUN_ID} in {took:.0f} s ({len(table) / took:.0f}/s)", flush=True)


if __name__ == "__main__":
    main()
