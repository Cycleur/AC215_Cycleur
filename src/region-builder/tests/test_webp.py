import io

import numpy as np
import pandas as pd
import pytest
from PIL import Image

import webp

ITEM = "cache/naip_tiles/154m_256px/ma_m_4207101_ne_19_060_20230901"


def aerial(seed):
    """A 256 x 256 tile with smooth shapes and some grain, like an aerial image (pure noise would not be)"""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:256, 0:256] / 256
    base = np.stack([np.sin(x * 6 + seed) * 60 + 110, np.cos(y * 5) * 50 + 120, np.sin((x + y) * 4) * 40 + 90], axis=-1)
    img = np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "PNG")
    return buf.getvalue()


def test_each_tile_has_one_place_in_a_tree_beside_the_png_tiles():
    assert webp.webp_path(f"{ITEM}/8a2a300c8407fff.png") == \
        "cache/naip_tiles_webp95/154m_256px/ma_m_4207101_ne_19_060_20230901/8a2a300c8407fff.webp"
    assert webp.webp_path("cache/naip_tiles/154m_256px/mosaic/8a2a300c8407fff.png").endswith("154m_256px/mosaic/8a2a300c8407fff.webp")
    for wrong in ("cache/other/x.png", f"{ITEM}/8a2a300c8407fff.jpg"):
        with pytest.raises(ValueError):
            webp.webp_path(wrong)


def test_a_webp_keeps_the_size_and_nearly_the_pixels_in_far_fewer_bytes_and_is_the_same_every_time():
    png = aerial(1)
    out = webp.to_webp(png)
    img = Image.open(io.BytesIO(out))
    assert img.format == "WEBP" and img.size == (256, 256) and img.mode == "RGB"
    before = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"), dtype=float)
    assert np.abs(np.asarray(img, dtype=float) - before).mean() < 5    # out of 255; mostly the grain (real tiles: 1 to 2)
    assert len(out) < 0.6 * len(png)
    assert webp.to_webp(png) == out


def test_tasks_share_the_tiles_in_blocks_without_overlap():
    items = list(range(10))
    parts = [webp.share(items, t, 3) for t in range(3)]
    assert sum(parts, []) == items and all(parts)
    assert webp.share(items, 0, 1) == items


@pytest.fixture
def bucket(tmp_path):
    """A local folder laid out like the bucket: region r1 with three good tiles, a damaged one, a missing one and a cell
    without a usable tile"""
    names = [f"8a2a300c84{i:02d}fff" for i in range(6)]
    paths = [f"{ITEM}/{h}.png" for h in names[:5]] + [None]
    (tmp_path / ITEM).mkdir(parents=True)
    for i, p in enumerate(paths[:3]):
        (tmp_path / p).write_bytes(aerial(i))
    (tmp_path / paths[3]).write_bytes(b"not a png")                   # damaged; paths[4] has no file at all
    cells = pd.DataFrame({"h3_index": names, "tile_path": paths, "tile_ok": [True] * 5 + [False],
                          "tile_reason": [None] * 5 + ["no NAIP"], "naip_year": pd.array([2023] * 5 + [None], "Int64")})
    (tmp_path / "regions/r1").mkdir(parents=True)
    cells.to_parquet(tmp_path / "regions/r1/cells.parquet", index=False)
    return tmp_path, cells


def test_tasks_convert_their_share_and_a_run_over_the_whole_region_writes_the_paths(bucket):
    root, cells = bucket
    lines = []
    made = [webp.convert(str(root), "r1", task, 2, log=lines.append)[0] for task in range(2)]
    assert sum(made) == 3
    assert "tile_path_webp" not in pd.read_parquet(root / "regions/r1/cells.parquet")    # tasks only convert

    made, failed = webp.convert(str(root), "r1", log=lines.append)                       # one task: nothing left to make
    assert made == 0 and sorted(failed) == sorted(cells.tile_path[3:5])
    after = pd.read_parquet(root / "regions/r1/cells.parquet")
    assert after.drop(columns="tile_path_webp").equals(cells)                            # the rest is as it was
    want = [webp.webp_path(p) for p in cells.tile_path[:3]]
    assert after.tile_path_webp[:3].tolist() == want and after.tile_path_webp[3:].isna().all()
    for p, w in zip(cells.tile_path[:3], want):
        assert (root / w).read_bytes() == webp.to_webp((root / p).read_bytes())          # the PNG is still there
    assert any("3 of 5 usable tiles have a WebP" in line for line in lines)


def test_a_training_set_gets_the_webps_of_its_tiles_in_every_split_and_nothing_else_is_written(bucket):
    root, cells = bucket
    table = pd.DataFrame({"cell_id": ["a_0", "a_1", "a_3"], "split": ["train", "val", "test"], "tile_path": cells.tile_path[[0, 1, 3]]})
    (root / "training/t1").mkdir(parents=True)
    table.to_parquet(root / "training/t1/dataset.parquet", index=False)
    before = {p: p.read_bytes() for p in root.rglob("*.parquet")}

    runs = [webp.convert_training(str(root), "t1", task, 2, log=print) for task in range(2)]
    assert sum(made for made, _ in runs) == 2 and sum((failed for _, failed in runs), []) == [cells.tile_path[3]]   # damaged
    for p in cells.tile_path[:2]:
        assert (root / webp.webp_path(p)).read_bytes() == webp.to_webp((root / p).read_bytes())
    assert not (root / webp.webp_path(cells.tile_path[2])).exists()                     # in the region, not in the table
    assert {p: p.read_bytes() for p in root.rglob("*.parquet")} == before               # no table changes
    assert webp.convert_training(str(root), "t1") == (0, [cells.tile_path[3]])           # again: only the damaged one is left
