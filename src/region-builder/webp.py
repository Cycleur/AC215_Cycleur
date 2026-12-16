"""WebP copies of the aerial tiles, about a quarter of the PNG size at quality 95. In a Live ride the Model Service is
limited by tile downloads (about 60 MB/s per instance), and training reads the same copies so the model learns on what it
scores. The PNGs stay as the source. On 1,006 Greater Boston cells the lossy copies moved scores by about a tenth of the
model's own error.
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
    """Bucket-relative path of a tile's WebP, in a tree beside the PNGs."""
    if not (png_path.startswith(PNG_ROOT) and png_path.endswith(".png")):
        raise ValueError(f"not a tile in {PNG_ROOT}: {png_path}")
    return WEBP_ROOT + png_path[len(PNG_ROOT):-len(".png")] + ".webp"


def to_webp(png):
    """PNG bytes -> WebP bytes. The same input gives the same bytes every time."""
    buf = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(buf, "WEBP", quality=QUALITY)
    return buf.getvalue()


def share(items, task, tasks):
    """One contiguous block of the sorted items per task, so tasks never overlap and each lists few folders."""
    n = len(items)
    return items[task * n // tasks:(task + 1) * n // tasks]


def existing(fs, base, paths):
    """The paths (relative to base) that exist, with one listing per folder."""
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
    """Make the missing WebPs for this task's share of the region's usable tiles; a single-task run also updates
    cells.parquet. root is gs://<bucket> or a local folder laid out like it. Returns (made, failed); unreadable tiles
    get no WebP."""
    fs, base = fsspec.core.url_to_fs(root)
    made, failed = convert_tiles(fs, base, share(region_tiles(fs, base, region), task, tasks), f"{region}: task {task + 1}/{tasks}", log)
    if tasks == 1:
        write_paths(root, region, log)
    return made, failed


def convert_training(root, training_id, task=0, tasks=1, log=print):
    """The same for the tiles of training/<training_id>/dataset.parquet. Training never falls back to the PNG, so a
    missing WebP stops it; check the failures this returns."""
    fs, base = fsspec.core.url_to_fs(root)
    return convert_tiles(fs, base, share(training_tiles(fs, base, training_id), task, tasks),
                         f"training {training_id}: task {task + 1}/{tasks}", log)


def convert_tiles(fs, base, tiles, name, log):
    """Make the WebPs of these PNG tiles that are still missing. Returns (made, failed)."""
    have = existing(fs, base, [webp_path(p) for p in tiles])
    todo = [p for p in tiles if webp_path(p) not in have]
    log(f"{name} has {len(todo):,} of its {len(tiles):,} tiles to convert")
    made, failed, started = 0, [], time.time()
    with ThreadPoolExecutor(os.cpu_count()) as pool:            # Pillow releases the GIL while decoding and encoding
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            data = fs.cat([f"{base}/{p}" for p in part], on_error="omit")
            got = [p for p in part if f"{base}/{p}" in data]
            out = dict(zip(got, pool.map(lambda p: _try(to_webp, data[f"{base}/{p}"]), got)))
            failed += [p for p in part if out.get(p) is None]
            files = {f"{base}/{webp_path(p)}": b for p, b in out.items() if b is not None}
            if "file" in fs.protocol:                               # local folders must exist before pipe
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
    except Exception:          # damaged or truncated PNG; the tile keeps only its PNG
        return None


def write_paths(root, region, log=print):
    """Write tile_path_webp into cells.parquet, empty where a tile has no WebP so the Model Service keeps the PNG.
    finish rewrites cells.parquet without this column, so run webp again after it."""
    fs, base = fsspec.core.url_to_fs(root)
    fs.invalidate_cache()                                         # so the listing sees the WebPs just written
    cells = read_cells(fs, base, region)
    want = cells.tile_path.where(cells.tile_ok).map(webp_path, na_action="ignore")
    have = existing(fs, base, list(want.dropna()))
    cells["tile_path_webp"] = want.where(want.isin(have))
    fs.pipe_file(f"{base}/regions/{region}/cells.parquet", cells.to_parquet(index=False))
    log(f"{region}: {len(have):,} of {int(cells.tile_ok.sum()):,} usable tiles have a WebP -> tile_path_webp in cells.parquet")
    return cells
