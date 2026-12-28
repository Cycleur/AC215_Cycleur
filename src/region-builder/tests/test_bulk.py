import io
import json
import os

import numpy as np
from PIL import Image

import pack
import roads

os.environ.setdefault("GREENPATH_BUCKET", "test-bucket")


def test_roads_scored_ahead_of_time():
    for tags in ({"highway": "residential"}, {"highway": "cycleway"}, {"highway": "service"},
                 {"highway": "service", "service": "alley"}, {"highway": "path", "access": "private", "bicycle": "yes"}):
        assert roads.keep(tags), tags
    for tags in ({"highway": "motorway"}, {"highway": "footway"}, {"highway": "track"}, {"building": "yes"},
                 {"highway": "service", "service": "parking_aisle"}, {"highway": "service", "service": "driveway"},
                 {"highway": "residential", "access": "private"}, {"highway": "path", "bicycle": "no"},
                 {"highway": "pedestrian", "area": "yes"}):
        assert not roads.keep(tags), tags


def test_cells_come_from_the_kept_roads_only():
    line = lambda tags, x: "\x1e" + json.dumps({"properties": tags, "geometry": {"coordinates": [[x, 0]]}}) + "\n"
    n, cells = roads.cells_of_lines([line({"highway": "residential"}, 1), line({"highway": "track"}, 2), "\n"],
                                    lambda coords: [f"cell{coords[0][0]}"])
    assert (n, cells) == (1, {"cell1"})


def tile(value):
    return np.full((256, 256, 3), value, np.uint8)


def test_a_pack_gives_each_tile_back_at_its_offset():
    tiles = pack.Pack(lambda img: img[0, 0, 0] == 0)
    tiles.write("a.png", tile(200))
    tiles.write("b.png", tile(0))
    assert np.array_equal(tiles.read("b.png"), tile(0))        # black tiles keep their pixels for seam patching
    data, offsets, lengths = tiles.join(["b.png", None, "a.png"])
    b, none, a = pack.cut(data, offsets, lengths)
    assert none == b"" and lengths[1] == 0 and sum(lengths) == len(data)
    assert np.asarray(Image.open(io.BytesIO(a)).convert("RGB")).mean() > 190
    assert np.asarray(Image.open(io.BytesIO(b)).convert("RGB")).mean() < 5


def test_tasks_are_numbered_on_cloud_run_and_on_batch(monkeypatch):
    import bulk

    for name in ("CLOUD_RUN_TASK_INDEX", "CLOUD_RUN_TASK_COUNT", "BATCH_TASK_INDEX", "BATCH_TASK_COUNT"):
        monkeypatch.delenv(name, raising=False)
    assert bulk.share() == (0, 1)
    monkeypatch.setenv("BATCH_TASK_INDEX", "3")
    monkeypatch.setenv("BATCH_TASK_COUNT", "16")
    assert bulk.share() == (3, 16)


def test_a_chunk_is_cropped_into_one_pack_and_marked_done(tmp_path, monkeypatch):
    import fsspec
    import pandas as pd

    import bulk

    class Item:
        id = "naip_1"

    def find_naip(cells):
        cells["naip_item"], cells["naip_date"], cells["naip_year"] = "naip_1", "2023-09-01", 2023
        return {"naip_1": Item()}, {"chunk1": []}

    def crop_from(item, jobs):                     # stands in for the imagery server: the third cell is off the image
        fractions = {}
        for (key, _, _, rel), value in zip(jobs, (200, 120, 0)):
            bulk.c.write_png(rel, tile(value))
            fractions[key] = float(value == 0)
        return fractions

    root = str(tmp_path)
    (tmp_path / "regions/r/chunks").mkdir(parents=True)     # object storage has no folders; a disk does
    for name, value in {"fs": fsspec.filesystem("file", auto_mkdir=True), "BUCKET": root, "gs": lambda rel: f"{root}/{rel}",
                        "find_naip": find_naip, "crop_from": crop_from, "STEPS": {}, "CROP_WORKERS": 1,
                        "write_png": bulk.c.write_png, "read_png": bulk.c.read_png, "cached_tiles": bulk.c.cached_tiles}.items():
        monkeypatch.setattr(bulk.c, name, value, raising=False)
    monkeypatch.setattr(bulk, "out", lambda region, rel: f"{root}/regions/{region}/{rel}")
    cells = pd.DataFrame({"h3_index": ["a", "b", "c"], "lat": [42.0] * 3, "lon": [-71.0] * 3, "chunk": "chunk1",
                          "area_id": "chunk1"})
    assert bulk.crop_chunk("r", "chunk1", cells)
    saved = pd.read_parquet(f"{root}/regions/r/chunks/chunk1.parquet")
    assert list(saved.columns) == bulk.COLS and list(saved.tile_ok) == [True, True, False]
    assert list(saved.tile_length > 0) == [True, True, False]
    with open(f"{root}/{saved.tile_path[0]}", "rb") as f:
        data = f.read()
    assert len(data) == saved.tile_length.sum()
    means = [np.asarray(Image.open(io.BytesIO(t)).convert("RGB")).mean() for t in pack.cut(data, saved.tile_offset[:2], saved.tile_length[:2])]
    assert means[0] > 190 and 110 < means[1] < 130
