"""
Scores H3 cells or raw images for main.py. The model and the cell index load once at import, which takes 10 to 20 s.
artifacts/ (best_model.pt, config.json, network.py) comes from `python cli.py --prepare` in src/deployment and is baked
into the image.
"""
import io
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import gcsfs
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import torch
from PIL import Image

import fusion                         # multitask outputs -> the 15 scores
from artifacts import network as N    # the same network.py as in training

BUCKET = os.environ["GREENPATH_BUCKET"]
DATASETS = os.environ["DATASETS"].split(",")      # datasets whose cells can be scored, e.g. 1026_Full_data
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"   # the L4 GPU on Cloud Run, the CPU locally and in tests
BATCH_SIZE = 256 if DEVICE == "cuda" else 64      # images per forward pass
# Region tiles are read as PNG or as region-builder's WebP copies (quality 95, tile_path_webp), a quarter of the bytes.
# WebP moves scores by about 0.005 on average. Dataset cells, and cells without a WebP copy, stay PNG.
IMAGE_FORMAT = os.environ.get("IMAGE_FORMAT", "png")
assert IMAGE_FORMAT in ("png", "webp"), f"IMAGE_FORMAT is png or webp, not {IMAGE_FORMAT}"

# On Cloud Run, --deploy sets this to the instance's CPU count. Unset locally, so torch picks.
if os.environ.get("TORCH_THREADS"):
    torch.set_num_threads(int(os.environ["TORCH_THREADS"]))

# Model config
CONFIG = json.load(open("artifacts/config.json"))
RUN_ID = CONFIG["run_id"]                         # e.g. dinov2_s-linear-seed42-ebcc811f
TRAINING_ID = CONFIG["settings"]["training_id"]   # training set, e.g. full_v2
# Only a multitask run has a fusion block; fusion.py mixes its outputs into the 15 scores.
FUSION = fusion.plan(CONFIG["targets"], CONFIG["fusion"]) if CONFIG.get("fusion") else None
TARGETS = FUSION[0] if FUSION else CONFIG["targets"]   # names of the 15 scores, in the order they are returned

# Build DINOv2 with its head or heads, then load the trained weights
MODEL = N.build_multitask_model() if FUSION else N.build_model(len(TARGETS))
N.load_weights(MODEL, "artifacts/best_model.pt")
MODEL.to(DEVICE).eval()
TRANSFORM = N.eval_transform()                    # preprocessing: resize to 224x224, normalize


def split_transform(transform):
    # Split the training transform in two. Image steps such as the resize run per image on the CPU, and ToTensor plus
    # Normalize run on the device for a whole batch. The arithmetic matches torchvision's, so the scores do not change.
    steps = list(getattr(transform, "transforms", [transform]))
    last = [type(step).__name__ for step in steps[-2:]]
    assert last[:1] in (["ToTensor"], ["MaybeToTensor"]) and last[1:] == ["Normalize"], f"unexpected preprocessing: {transform}"
    *image_steps, _, normalize = steps
    as_tensor = lambda v: torch.as_tensor(v, dtype=torch.float32, device=DEVICE).view(1, -1, 1, 1)
    return image_steps, as_tensor(normalize.mean), as_tensor(normalize.std)


IMAGE_STEPS, MEAN, STD = split_transform(TRANSFORM)
# One decode pool shared by all requests, a thread per CPU. Pillow releases the GIL, so decoding uses every core, and
# concurrent requests share the pool instead of each starting its own threads.
DECODE_POOL = ThreadPoolExecutor(int(os.environ.get("TORCH_THREADS") or os.cpu_count()), thread_name_prefix="decode")

# Bucket access: the mounted gcloud login locally, the service's own service account on Cloud Run
FS = gcsfs.GCSFileSystem(token="google_default")


# Cell index: one row per H3 cell with tile_path, tile_ok and tile_reason, from region-builder's regions and the DATASETS
# cells. A cell in both keeps the region's tile, the newest NAIP and the one its precomputed scores were made from.
# Regions added while the service runs are picked up when a request asks for unknown cells, at most once a minute.
REGION_CELLS = f"{BUCKET}/regions/*/cells.parquet"
SEEN = {}                                                         # region cells file -> when it was last written


def read_cells(files):
    data = FS.cat(files)                                          # parallel download, {path: bytes}
    return pd.concat(cells_of(data[f]) for f in files)           # in the order given


def cells_of(data):
    # With IMAGE_FORMAT=webp, tile_path points to the WebP copy wherever the file lists one
    columns = ["h3_index", "tile_path", "tile_ok", "tile_reason"]
    webp = IMAGE_FORMAT == "webp" and "tile_path_webp" in pq.read_schema(io.BytesIO(data)).names
    cells = pd.read_parquet(io.BytesIO(data), columns=columns + ["tile_path_webp"] * webp)
    if webp:
        cells["tile_path"] = cells.pop("tile_path_webp").fillna(cells.tile_path)
    return cells


def best(cells):
    # When a cell is in two files, keep the usable tile, or the first one when both are usable
    return cells.sort_values("tile_ok", ascending=False, kind="stable").drop_duplicates("h3_index").set_index("h3_index")


def region_files():
    FS.invalidate_cache(f"{BUCKET}/regions")                     # list the bucket again, so new regions show up
    return {path: info["updated"] for path, info in FS.glob(REGION_CELLS, detail=True).items()}


def load_index():
    files = [f for d in DATASETS for f in FS.glob(f"{BUCKET}/datasets/{d}/cells/*.parquet")]   # one file per area
    assert files, f"no cells found in gs://{BUCKET}/datasets/{{{','.join(DATASETS)}}}/cells/"
    SEEN.update(region_files())
    return best(read_cells(list(SEEN) + files))                  # regions first: they win when a cell is in both


# batch_score.py imports this module for the model alone: it reads its own cells and needs no index in memory
INDEX = None if os.environ.get("NO_CELL_INDEX") else load_index()
_look = {"lock": Lock(), "at": time.monotonic()}


def add_new_regions():
    # Put cells of regions written since the last look ahead of the existing index
    global INDEX
    with _look["lock"]:
        if time.monotonic() - _look["at"] < 60:
            return
        _look["at"] = time.monotonic()
        files = region_files()
        new = [path for path, updated in files.items() if SEEN.get(path) != updated]
        if new:
            INDEX = best(pd.concat([read_cells(new), INDEX.reset_index()]))
            SEEN.update(files)
print(json.dumps({"severity": "INFO", "message": "Model ready", "service": "model-service", "event": "model_ready",
                  "request_id": None, "trace_id": None, "model_run_id": RUN_ID, "training_id": TRAINING_ID,
                  "target_count": len(TARGETS), "fused": FUSION is not None, "cell_count": 0 if INDEX is None else len(INDEX),
                  "image_format": IMAGE_FORMAT, "device": DEVICE,
                  "webp_cell_count": 0 if INDEX is None else int(INDEX.tile_path.str.endswith(".webp").sum())}), flush=True)


def decode(data):
    # Image bytes -> 3 x 224 x 224 uint8, resized as in training. Runs on the CPU.
    img = Image.open(io.BytesIO(data)).convert("RGB")
    for step in IMAGE_STEPS:
        img = step(img)
    return torch.from_numpy(np.array(img, dtype=np.uint8)).permute(2, 0, 1)


def model_input(batch):
    # ToTensor and Normalize for a whole uint8 batch, on the device
    return batch.to(DEVICE).float().div_(255).sub_(MEAN).div_(STD)  # copying uint8 moves 4x fewer bytes than float32


# Score raw PNG or WebP bytes, returning {score name: 0-1} per image. While the model runs on one batch, the pool already
# decodes the next. If timings is given, decode and model seconds are added to it for main.py's log line.
@torch.inference_mode()
def score_images(images, timings=None):
    timings = {} if timings is None else timings
    parts = [images[i:i + BATCH_SIZE] for i in range(0, len(images), BATCH_SIZE)]
    start = lambda k: [DECODE_POOL.submit(decode, b) for b in parts[k]] if k < len(parts) else []
    rows, pending = [], start(0)
    for k in range(len(parts)):
        t0 = time.perf_counter()
        x = torch.stack([f.result() for f in pending])
        pending = start(k + 1)
        t1 = time.perf_counter()
        out = MODEL(model_input(x)).float().cpu().numpy()  # .cpu() waits for the GPU to finish, so the timing is right
        rows += (fusion.fuse(out, FUSION) if FUSION else out).tolist()
        timings["decode"] = timings.get("decode", 0) + t1 - t0
        timings["model"] = timings.get("model", 0) + time.perf_counter() - t1
    return [dict(zip(TARGETS, (round(v, 4) for v in row))) for row in rows]


# Score H3 cells, one {"h3_index", "status", "scores"} per cell in request order. status is ok, not_downloaded when no
# dataset or region has the cell, or the collector's reason the tile is unusable (no_naip_coverage, mostly_black),
# and then scores is null.
def score_cells(h3_indices, timings=None):
    timings = {} if timings is None else timings
    found = INDEX.reindex(h3_indices)                             # unknown cells get an empty row
    if found.tile_ok.isna().any():                                # unknown cells may be in a region added since startup
        add_new_regions()
        found = INDEX.reindex(h3_indices)
    usable = found.tile_ok.eq(True).to_numpy()                    # has a usable tile
    status = found.tile_reason.fillna("not_downloaded").where(~usable, "ok")
    paths = [f"{BUCKET}/{p}" for p in found.tile_path[usable]]
    t0 = time.perf_counter()
    images = FS.cat(paths) if paths else {}                       # parallel download, {path: bytes}
    timings["download"] = time.perf_counter() - t0
    timings["download_bytes"] = sum(len(b) for b in images.values())
    scores = iter(score_images([images[p] for p in paths], timings))
    return [{"h3_index": h, "status": s, "scores": next(scores) if u else None}
            for h, s, u in zip(h3_indices, status, usable)]
