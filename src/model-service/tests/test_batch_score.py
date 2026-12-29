"""batch_score.py with the stand-ins of conftest.py: packs are read once and every tile is cut out at its offset."""
import io

import numpy as np
import pandas as pd
import pytest
import torch

import batch_score
import fusion
import scorer
from conftest import BUCKET, png


def test_packed_and_loose_tiles_score_the_same(bucket):
    white, black = png(255), png(0)
    bucket.put("packs/c.pack", white + black)
    bucket.put("loose/w.png", white)
    bucket.put("loose/b.png", black)
    packed = pd.DataFrame({"h3_index": ["w", "b", "gone"], "tile_path": ["packs/c.pack", "packs/c.pack", None],
                           "tile_ok": [True, True, False], "tile_offset": [0, len(white), 0],
                           "tile_length": [len(white), len(black), 0]})
    loose = pd.DataFrame({"h3_index": ["w", "b"], "tile_path": ["loose/w.png", "loose/b.png"], "tile_ok": [True, True]})
    for cells in (packed, loose):
        table = batch_score.score_table(cells, BUCKET, half=True)
        assert list(table.h3_index) == ["w", "b"]
        assert list(table.score_0) == [1.0, 0.0]


def test_scores_stay_with_their_cells_across_batches_and_parts(bucket):
    greys = [(7 * i) % 256 for i in range(300)]        # a different grey for neighbouring tiles
    rows = []
    for p in range(5):                                 # packs of 70, 70, 70, 70 and 20 tiles
        tiles = [png(g) for g in greys[70 * p:70 * p + 70]]
        bucket.put(f"packs/p{p}.pack", b"".join(tiles))
        offset = 0
        for tile in tiles:
            rows.append((f"cell{len(rows):03d}", f"packs/p{p}.pack", True, offset, len(tile)))
            offset += len(tile)
    cells = pd.DataFrame(rows, columns=["h3_index", "tile_path", "tile_ok", "tile_offset", "tile_length"])
    for parts_dir in (None, f"{BUCKET}/regions/r/score_parts/test-run"):
        table = batch_score.score_table(cells, BUCKET, True, parts_dir, part_cells=100)
        assert list(table.h3_index) == list(cells.h3_index)
        assert max(abs(s - g / 255) for s, g in zip(table.score_0, greys)) < 1e-3


def test_a_cut_off_run_carries_on_from_its_saved_parts(bucket, monkeypatch):
    white, black = png(255), png(0)
    bucket.put("packs/a.pack", white + black)
    bucket.put("packs/b.pack", black + white)
    cells = pd.DataFrame({"h3_index": ["a1", "a2", "b1", "b2"], "tile_path": ["packs/a.pack"] * 2 + ["packs/b.pack"] * 2,
                          "tile_ok": [True] * 4, "tile_offset": [0, len(white), 0, len(black)],
                          "tile_length": [len(white), len(black), len(black), len(white)]})
    parts_dir = f"{BUCKET}/regions/r/score_parts/test-run"
    first = batch_score.score_table(cells, BUCKET, True, parts_dir, part_cells=2)
    saved = sorted(bucket.glob(f"{parts_dir}/*.parquet"))
    assert len(saved) == 2
    del bucket.files[saved[1]]                  # as if the machine was taken back before the second part was saved

    scored = []
    run_model = batch_score.run_model
    monkeypatch.setattr(batch_score, "run_model", lambda batch, half: scored.append(len(batch)) or run_model(batch, half))
    second = batch_score.score_table(cells, BUCKET, True, parts_dir, part_cells=2)
    pd.testing.assert_frame_equal(first, second)
    assert list(second.h3_index) == ["a1", "a2", "b1", "b2"] and list(second.score_0) == [1.0, 0.0, 0.0, 1.0]
    assert scored == [2]                        # only the lost part was scored again


class TwoHeads(torch.nn.Module):
    """Stand-in for the two-head network: street__a, street__b and aerial__a, each a different share of the brightness."""

    def forward(self, x):
        return x.mean(dim=(1, 2, 3)).unsqueeze(1) * torch.tensor([1.0, 0.5, 0.2])


def test_a_two_head_run_keeps_its_raw_outputs_beside_the_scores(bucket, monkeypatch):
    raw_names = ["street__a", "street__b", "aerial__a"]
    plan = fusion.plan(raw_names, {"outputs": ["a", "b"], "w": {"a": 0.3, "b": 1.0}, "c": {"a": 0.1, "b": 0.0}})
    monkeypatch.setattr(scorer, "MODEL", TwoHeads())
    monkeypatch.setattr(scorer, "FUSION", plan)
    monkeypatch.setattr(scorer, "TARGETS", ["a", "b"])
    monkeypatch.setattr(batch_score, "RAW", raw_names)
    white, black = png(255), png(0)
    bucket.put("packs/c.pack", white + black)
    cells = pd.DataFrame({"h3_index": ["w", "b"], "tile_path": ["packs/c.pack"] * 2, "tile_ok": [True, True],
                          "tile_offset": [0, len(white)], "tile_length": [len(white), len(black)]})
    batch_score.save(batch_score.score_table(cells, BUCKET, half=True), f"{BUCKET}/regions/r")

    read = lambda folder: pd.read_parquet(io.BytesIO(bucket.files[f"{BUCKET}/regions/r/{folder}/test-run.parquet"][0]))
    scores, raw = read("scores"), read("raw")
    assert list(scores.columns) == ["h3_index", "a", "b"] and list(raw.columns) == ["h3_index", *raw_names]
    np.testing.assert_allclose(raw[raw_names], [[1.0, 0.5, 0.2], [0.0, 0.0, 0.0]], atol=1e-4)
    np.testing.assert_allclose(scores[["a", "b"]], [[0.3 * 1.0 + 0.7 * 0.2 + 0.1, 0.5], [0.1, 0.0]], atol=1e-4)
    np.testing.assert_allclose(fusion.fuse(raw[raw_names].to_numpy(), plan), scores[["a", "b"]], atol=2e-4)


def test_a_single_head_run_has_no_raw_file(bucket):
    bucket.put("loose/w.png", png(255))
    cells = pd.DataFrame({"h3_index": ["w"], "tile_path": ["loose/w.png"], "tile_ok": [True]})
    batch_score.save(batch_score.score_table(cells, BUCKET, half=True), f"{BUCKET}/regions/r")
    assert [f for f in bucket.files if "/regions/r/" in f] == [f"{BUCKET}/regions/r/scores/test-run.parquet"]


def test_every_region_goes_to_one_task():
    regions = ["state_tx", "state_ca", "state_de"]
    env = lambda i, n: {"CLOUD_RUN_TASK_INDEX": str(i), "CLOUD_RUN_TASK_COUNT": str(n)}
    assert [batch_score.pick(regions, env(i, 3)) for i in range(3)] == regions
    assert batch_score.pick(["state_ri"], {}) == "state_ri"         # not on Cloud Run
    with pytest.raises(SystemExit, match="3 regions for 1 task"):
        batch_score.pick(regions, env(0, 1))
