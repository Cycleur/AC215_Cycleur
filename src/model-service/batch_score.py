"""Scores a bulk-built region on a GPU, straight from its tile packs, without the online service.

  python batch_score.py REGION [--full]

Reads gs://<GREENPATH_BUCKET>/regions/<REGION>/cells.parquet and writes scores/<model_run_id>.parquet there, in the
layout region-builder's score writes, so network-sync reads it unchanged. Cells without tile_offset (one file per
tile) work too. The model runs in half precision unless --full: the same scores to within 0.01, about twice as fast.
"""
import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor

os.environ["NO_CELL_INDEX"] = "1"               # before scorer is imported: it only lends us the model

import pandas as pd
import torch

import scorer

PACKS_AHEAD = 4                                 # packs downloading while the GPU works
BATCH = scorer.BATCH_SIZE


def groups(cells):
    """[(cells of one object, how to get their image bytes)]: a pack is read once, loose tiles in small lists."""
    if "tile_offset" in cells.columns:
        return [(part, True) for _, part in cells.groupby("tile_path", sort=True)]
    return [(cells.iloc[i:i + 1000], False) for i in range(0, len(cells), 1000)]


def fetch(part, packed, root):
    if not packed:
        paths = [f"{root}/{p}" for p in part.tile_path]
        data = scorer.FS.cat(paths)
        return [data[p] for p in paths]
    path = f"{root}/{part.tile_path.iloc[0]}"
    data = scorer.FS.cat([path])[path]
    return [data[o:o + n] for o, n in zip(part.tile_offset, part.tile_length)]


@torch.inference_mode()
def run_model(images, half):
    tensors = list(scorer.DECODE_POOL.map(scorer.decode, images))
    x = scorer.model_input(torch.stack(tensors))
    with torch.autocast(scorer.DEVICE, dtype=torch.float16, enabled=half and scorer.DEVICE == "cuda"):
        output = scorer.MODEL(x)
    output = output.float().cpu().numpy()
    return scorer.fusion.fuse(output, scorer.FUSION) if scorer.FUSION else output


def score_table(cells, root, half):
    """h3_index and the 15 scores (float32, 4 decimals as the service returns them) of every usable cell."""
    cells = cells[cells.tile_ok]
    parts, ids, rows = groups(cells), [], []
    with ThreadPoolExecutor(PACKS_AHEAD) as ex:
        waiting = {}
        for k, (part, packed) in enumerate(parts):
            for j in range(k, min(k + PACKS_AHEAD, len(parts))):
                waiting.setdefault(j, ex.submit(fetch, *parts[j], root))
            images = waiting.pop(k).result()
            for i in range(0, len(images), BATCH):
                rows.extend(run_model(images[i:i + BATCH], half).tolist())
            ids.extend(part.h3_index)
    table = pd.DataFrame(rows, columns=scorer.TARGETS).round(4).astype("float32")
    table.insert(0, "h3_index", ids)
    return table


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("region")
    p.add_argument("--full", action="store_true", help="full precision, as the online service scores")
    a = p.parse_args()
    started = time.time()
    folder = f"{scorer.BUCKET}/regions/{a.region}"
    with scorer.FS.open(f"{folder}/cells.parquet", "rb") as f:
        cells = pd.read_parquet(f)
    table = score_table(cells, scorer.BUCKET, not a.full)
    target = f"{folder}/scores/{scorer.RUN_ID}.parquet"
    with scorer.FS.open(target, "wb") as f:
        table.to_parquet(f, index=False)
    took = time.time() - started
    print(f"{a.region}: {len(table):,} cells scored by {scorer.RUN_ID} in {took:.0f} s ({len(table) / took:.0f}/s)", flush=True)


if __name__ == "__main__":
    main()
