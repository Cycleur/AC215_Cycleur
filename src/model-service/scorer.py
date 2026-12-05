"""
The Model Service's "kitchen": at startup it gets the model and the cell index ready, then scores cells or images as they come in. main.py only takes requests and returns results.
At startup (on import, once, about 10-20 s): read artifacts/config.json (run_id, names and order of the 15 scores), build the model and load the trained weights
with the training network.py, then build the cell index (which aerial tile in the bucket belongs to each H3 cell) from cells/*.parquet
of each dataset in DATASETS and from regions/*/cells.parquet (region-builder); regions added later are read when first asked for.
With IMAGE_FORMAT=webp a region's cells are scored from the WebP copies of their tiles (region-builder webp), a quarter of the bytes to download.
The 3 files in artifacts/ (best_model.pt, config.json, network.py) are prepared by `python cli.py --prepare` in src/deployment and baked into the image at build time.
"""
import io
import json
import os
import time
from threading import Lock

import gcsfs
import pandas as pd
import pyarrow.parquet as pq
import torch
from PIL import Image

from artifacts import network as N    # the same network.py used in training: build model, preprocess, load weights

BUCKET = os.environ["GREENPATH_BUCKET"]
DATASETS = os.environ["DATASETS"].split(",")      # areas that can be scored = cells in these datasets with downloaded aerial tiles, e.g. 1026_Full_data
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"   # the L4 GPU on Cloud Run; the CPU on a laptop or in tests
BATCH_SIZE = 256 if DEVICE == "cuda" else 64      # how many images the model computes at once
# Which copy of a region's tiles to download: png, or webp (region-builder's WebP 95 copy, tile_path_webp in cells.parquet;
# a cell without one keeps its PNG). Dataset cells are always PNG. Scores move about 0.005 on average (0-1) with webp
IMAGE_FORMAT = os.environ.get("IMAGE_FORMAT", "png")
assert IMAGE_FORMAT in ("png", "webp"), f"IMAGE_FORMAT is png or webp, not {IMAGE_FORMAT}"

# How many CPU threads to use: on Cloud Run --deploy sets it to the number of CPUs this instance gets; not set locally, so torch's default
if os.environ.get("TORCH_THREADS"):
    torch.set_num_threads(int(os.environ["TORCH_THREADS"]))

# Step 1: model info
CONFIG = json.load(open("artifacts/config.json"))
RUN_ID = CONFIG["run_id"]                         # e.g. dinov2_s-linear-seed42-ebcc811f
TRAINING_ID = CONFIG["settings"]["training_id"]   # which training set it was trained on, e.g. full_v2
TARGETS = CONFIG["targets"]                       # names of the 15 scores, order = the order of the model outputs

# Step 2: the model. First build the full DINOv2 + linear layer, then swap in the trained part; eval() = score only, no training
MODEL = N.build_model(len(TARGETS))
N.load_weights(MODEL, "artifacts/best_model.pt")
MODEL.to(DEVICE).eval()
TRANSFORM = N.eval_transform()                    # preprocessing: resize to 224x224, normalize

# Tool to read/write the bucket. Identity: locally = the mounted gcloud login; Cloud Run = the service account attached to the service
FS = gcsfs.GCSFileSystem(token="google_default")


# Step 3: cell index. Outputs one table: rows = H3 cells, columns = tile_path (path of the aerial tile in the bucket), tile_ok (can the image be used), tile_reason (why it can't)
# It comes from the regions made by region-builder and from the training datasets in DATASETS. Regions can be added while
# the service runs: a request with cells the index does not know makes it look for new regions (at most once a minute).
# A cell in both keeps the region's tile: the newest NAIP, the one the region's precomputed scores are made from.
REGION_CELLS = f"{BUCKET}/regions/*/cells.parquet"
SEEN = {}                                                         # region cells file -> when it was last written


def read_cells(files):
    data = FS.cat(files)                                          # download these small files in parallel: {path: file bytes}
    return pd.concat(cells_of(data[f]) for f in files)           # in the order given


def cells_of(data):
    # h3_index, tile_path, tile_ok, tile_reason; with IMAGE_FORMAT=webp, tile_path is the WebP where the file lists one
    columns = ["h3_index", "tile_path", "tile_ok", "tile_reason"]
    webp = IMAGE_FORMAT == "webp" and "tile_path_webp" in pq.read_schema(io.BytesIO(data)).names
    cells = pd.read_parquet(io.BytesIO(data), columns=columns + ["tile_path_webp"] * webp)
    if webp:
        cells["tile_path"] = cells.pop("tile_path_webp").fillna(cells.tile_path)
    return cells


def best(cells):
    # When the same cell is in two files, keep the image that can be used (the first one when both can)
    return cells.sort_values("tile_ok", ascending=False, kind="stable").drop_duplicates("h3_index").set_index("h3_index")


def region_files():
    FS.invalidate_cache(f"{BUCKET}/regions")                     # list the bucket again, so new regions show up
    return {path: info["updated"] for path, info in FS.glob(REGION_CELLS, detail=True).items()}


def load_index():
    files = [f for d in DATASETS for f in FS.glob(f"{BUCKET}/datasets/{d}/cells/*.parquet")]   # one file per area
    assert files, f"no cells found in gs://{BUCKET}/datasets/{{{','.join(DATASETS)}}}/cells/"
    SEEN.update(region_files())
    return best(read_cells(list(SEEN) + files))                  # regions first: they win when a cell is in both


INDEX = load_index()
_look = {"lock": Lock(), "at": time.monotonic()}


def add_new_regions():
    # Put the cells of regions written since the last look in front of the index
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
                  "target_count": len(TARGETS), "cell_count": len(INDEX), "image_format": IMAGE_FORMAT,
                  "webp_cell_count": int(INDEX.tile_path.str.endswith(".webp").sum()), "device": DEVICE}), flush=True)


# A batch of images (raw bytes of PNG or WebP files), one set of scores per image {score name: 0-1}
# Same as in training: open image, convert to RGB, preprocess (on the CPU), model (on the GPU if there is one); BATCH_SIZE images at a time
# timings: when given, the seconds spent decoding images (CPU) and running the model (GPU) are added to it, for the log line in main.py
@torch.inference_mode()                           # scoring only: no gradients, faster and less memory
def score_images(images, timings=None):
    timings = {} if timings is None else timings
    rows = []
    for i in range(0, len(images), BATCH_SIZE):
        t0 = time.perf_counter()
        x = torch.stack([TRANSFORM(Image.open(io.BytesIO(b)).convert("RGB")) for b in images[i:i + BATCH_SIZE]])
        t1 = time.perf_counter()
        rows += MODEL(x.to(DEVICE)).cpu().tolist()    # .cpu() waits for the GPU to finish, so the timing is right
        timings["decode"] = timings.get("decode", 0) + t1 - t0
        timings["model"] = timings.get("model", 0) + time.perf_counter() - t1
    return [dict(zip(TARGETS, (round(v, 4) for v in row))) for row in rows]


# A batch of H3 cells, one result per cell, same order as the request: {"h3_index", "status", "scores"}
# status: ok = scored; not_downloaded = not among the cells of DATASETS or of any region;
#         no_naip_coverage / mostly_black = the collector decided this cell's aerial tile can't be used (no NAIP / mostly black), not scored, scores is null
def score_cells(h3_indices, timings=None):
    timings = {} if timings is None else timings
    found = INDEX.reindex(h3_indices)                             # look up the index in request order; cells not found get an empty row
    if found.tile_ok.isna().any():                                # cells it never heard of: maybe a region added since the start
        add_new_regions()
        found = INDEX.reindex(h3_indices)
    usable = found.tile_ok.eq(True).to_numpy()                    # has an image, and the image can be used
    status = found.tile_reason.fillna("not_downloaded").where(~usable, "ok")
    paths = [f"{BUCKET}/{p}" for p in found.tile_path[usable]]
    t0 = time.perf_counter()
    images = FS.cat(paths) if paths else {}                       # download these images from the bucket in parallel: {path: image bytes}; nothing to download when no cell is usable
    timings["download"] = time.perf_counter() - t0
    timings["download_bytes"] = sum(len(b) for b in images.values())
    scores = iter(score_images([images[p] for p in paths], timings))
    return [{"h3_index": h, "status": s, "scores": next(scores) if u else None}
            for h, s, u in zip(h3_indices, status, usable)]
