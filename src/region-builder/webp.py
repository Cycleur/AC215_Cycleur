"""WebP copies of the aerial tiles, for the Model Service: in a Live ride it downloads every tile of the ride, and
the download is what limits it (about 60 MB/s per instance). A WebP at quality 95 is about a quarter of the PNG.
Training reads the same copies (model-training, --image-format webp), so the model learns on the images it scores.

The PNG tiles stay where they are: they are the way back (another quality, another format). Each WebP goes into a tree beside them,
  cache/naip_tiles/154m_256px/<naip item>/<h3>.png  ->  cache/naip_tiles_webp95/154m_256px/<naip item>/<h3>.webp
256 x 256 RGB like the PNG, but lossy: on 1,006 Greater Boston cells the scores moved about a tenth of the model's own error.

convert() makes the WebPs of a region that are still missing (on Cloud Run each task makes its own share). A run over the
whole region (one task) then writes their paths into cells.parquet, column tile_path_webp: empty where a tile has none
(the Model Service then keeps the PNG). finish writes cells.parquet anew, without the column: run webp again after it.
convert_training() makes the WebPs of a training table's tiles (all splits); the trainer finds them by webp_path, so
nothing else is written.
"""
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor

import fsspec
import pandas as pd
from PIL import Image

QUALITY = 95
PNG_ROOT = "cache/naip_tiles/"
WEBP_ROOT = f"cache/naip_tiles_webp{QUALITY}/"
BATCH = 500                       # tiles per download and upload (about 65 MB of PNG)


def webp_path(png_path):
    """Where the WebP of a tile goes (paths relative to the bucket)"""
    if not (png_path.startswith(PNG_ROOT) and png_path.endswith(".png")):
        raise ValueError(f"not a tile in {PNG_ROOT}: {png_path}")
    return WEBP_ROOT + png_path[len(PNG_ROOT):-len(".png")] + ".webp"


def to_webp(png):
    """PNG bytes -> WebP bytes. The same input gives the same bytes every time."""
    buf = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(buf, "WEBP", quality=QUALITY)
    return buf.getvalue()


def share(items, task, tasks):
    """Task `task` of `tasks` takes one block of the sorted items: the tasks never overlap and each lists few folders"""
    n = len(items)
    return items[task * n // tasks:(task + 1) * n // tasks]


def existing(fs, base, paths):
    """Which of these paths (relative to base) are there: one listing per folder"""
    found = set()
    for folder in sorted({p.rsplit("/", 1)[0] for p in paths}):
        found.update(f[len(base) + 1:] for f in fs.find(f"{base}/{folder}"))
    return found & set(paths)


def read_cells(fs, base, region, columns=None):
    return pd.read_parquet(io.BytesIO(fs.cat_file(f"{base}/regions/{region}/cells.parquet")), columns=columns)


def region_tiles(fs, base, region):
    cells = read_cells(fs, base, region, ["tile_path", "tile_ok"])
    return sorted(set(cells.tile_path[cells.tile_ok]))


def training_tiles(fs, base, training_id):
    cells = pd.read_parquet(io.BytesIO(fs.cat_file(f"{base}/training/{training_id}/dataset.parquet")), columns=["tile_path"])
    return sorted(set(cells.tile_path.dropna()))


def convert(root, region, task=0, tasks=1, log=print):
    """Make the missing WebPs of this task's share of the region's usable tiles. root: gs://<bucket> or a local folder
    laid out like the bucket. Returns (made, failed): a tile that cannot be read or decoded is left without a WebP."""
    fs, base = fsspec.core.url_to_fs(root)
    made, failed = convert_tiles(fs, base, share(region_tiles(fs, base, region), task, tasks), f"{region}: task {task + 1}/{tasks}", log)
    if tasks == 1:
        write_paths(root, region, log)
    return made, failed


def convert_training(root, training_id, task=0, tasks=1, log=print):
    """The same for the tiles of training/<training_id>/dataset.parquet. A tile left without a WebP stops the training
    that reads WebPs (it never falls back to the PNG), so the failures are listed here."""
    fs, base = fsspec.core.url_to_fs(root)
    return convert_tiles(fs, base, share(training_tiles(fs, base, training_id), task, tasks),
                         f"training {training_id}: task {task + 1}/{tasks}", log)


def convert_tiles(fs, base, tiles, name, log):
    """Make the WebPs of these PNG tiles that are still missing. Returns (made, failed)."""
    have = existing(fs, base, [webp_path(p) for p in tiles])
    todo = [p for p in tiles if webp_path(p) not in have]
    log(f"{name} has {len(todo):,} of its {len(tiles):,} tiles to convert")
    made, failed, started = 0, [], time.time()
    with ThreadPoolExecutor(os.cpu_count()) as pool:            # Pillow lets go of the GIL while it decodes and encodes
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            data = fs.cat([f"{base}/{p}" for p in part], on_error="omit")
            got = [p for p in part if f"{base}/{p}" in data]
            out = dict(zip(got, pool.map(lambda p: _try(to_webp, data[f"{base}/{p}"]), got)))
            failed += [p for p in part if out.get(p) is None]
            files = {f"{base}/{webp_path(p)}": b for p, b in out.items() if b is not None}
            if "file" in fs.protocol:                               # a local folder: make the folders first
                for parent in {f.rsplit("/", 1)[0] for f in files}:
                    fs.makedirs(parent, exist_ok=True)
            fs.pipe(files)
            made += len(files)
            took = time.time() - started
            log(f"{name}: {made + len(failed):,}/{len(todo):,} tiles in {took:.0f} s "
                f"({(made + len(failed)) / took:.0f}/s), {len(failed)} failed")
    if failed:
        log(f"{name}: no WebP for {len(failed)} tiles that could not be read, e.g. {failed[:3]}")
    return made, failed


def _try(fn, arg):
    try:
        return fn(arg)
    except Exception:          # a damaged or truncated PNG: that tile keeps only its PNG
        return None


def write_paths(root, region, log=print):
    """cells.parquet with tile_path_webp: the WebP of each usable tile that has one, else empty"""
    fs, base = fsspec.core.url_to_fs(root)
    fs.invalidate_cache()                                         # list the folders again, with the WebPs just written
    cells = read_cells(fs, base, region)
    want = cells.tile_path.where(cells.tile_ok).map(webp_path, na_action="ignore")
    have = existing(fs, base, list(want.dropna()))
    cells["tile_path_webp"] = want.where(want.isin(have))
    fs.pipe_file(f"{base}/regions/{region}/cells.parquet", cells.to_parquet(index=False))
    log(f"{region}: {len(have):,} of {int(cells.tile_ok.sum()):,} usable tiles have a WebP -> tile_path_webp in cells.parquet")
    return cells
