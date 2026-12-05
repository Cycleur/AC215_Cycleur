"""How scorer.py finds each cell's tile and scores it (stand-ins: conftest.py)."""
import io
import time

import pandas as pd
import pytest
import torch
from PIL import Image
from torchvision.transforms import Compose, Normalize, Resize, ToTensor

import scorer
from conftest import Bucket, cells, png


def test_the_index_holds_the_dataset_and_the_region_cells():
    assert sorted(scorer.INDEX.index) == ["a", "b", "c", "d"]


def test_a_usable_tile_wins_when_a_cell_is_in_two_files():
    both = pd.DataFrame({"h3_index": ["x", "x"], "tile_path": [None, "t.png"], "tile_ok": [False, True],
                         "tile_reason": ["mostly_black", None]})
    assert scorer.best(both).loc["x", "tile_path"] == "t.png"


def test_a_region_tile_wins_over_the_dataset_tile_of_the_same_cell(bucket):
    # region r2 has cell a too, with its own (black) tile: the region's is newer and makes its precomputed scores
    bucket.put("regions/r2/cells.parquet", cells(("a", "tiles/b.png", True, None)))
    scorer.INDEX = scorer.load_index()
    assert scorer.score_cells(["a"])[0]["scores"]["score_0"] == 0.0


def webp(brightness):
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (brightness,) * 3).save(out, "WEBP", lossless=True)
    return out.getvalue()


def region_with_webp(bucket):
    """Region r3 after region-builder webp: cell f has a WebP (black, so a test can tell it from its white PNG), cell g none"""
    out = io.BytesIO()
    pd.DataFrame({"h3_index": ["f", "g"], "tile_path": ["tiles/a.png", "tiles/a.png"], "tile_ok": [True, True],
                  "tile_reason": [None, None], "tile_path_webp": ["webp/f.webp", None]}).to_parquet(out)
    bucket.put("regions/r3/cells.parquet", out.getvalue())
    bucket.put("webp/f.webp", webp(0))


@pytest.mark.parametrize("image_format, f_score", [("png", 1.0), ("webp", 0.0)])
def test_with_webp_a_region_cell_is_scored_from_its_webp_and_a_cell_without_one_from_its_png(bucket, monkeypatch, image_format, f_score):
    region_with_webp(bucket)
    monkeypatch.setattr(scorer, "IMAGE_FORMAT", image_format)
    scorer.INDEX = scorer.load_index()
    f, g, a = scorer.score_cells(["f", "g", "a"])                    # a: a dataset cell, which has no WebP: always its PNG
    assert (f["scores"]["score_0"], g["scores"]["score_0"], a["scores"]["score_0"]) == (f_score, 1.0, 1.0)


def test_cells_come_back_in_request_order_with_the_reason_when_unscored():
    results = scorer.score_cells(["c", "d", "unknown", "a"])
    assert [(r["h3_index"], r["status"]) for r in results] == [
        ("c", "no_naip_coverage"), ("d", "ok"), ("unknown", "not_downloaded"), ("a", "ok")]
    assert results[0]["scores"] is None and results[2]["scores"] is None


def test_each_cell_is_scored_from_its_own_tile():
    white, black = scorer.score_cells(["a", "b"])
    assert white["scores"] == {target: 1.0 for target in scorer.TARGETS}
    assert black["scores"] == {target: 0.0 for target in scorer.TARGETS}


def test_images_are_scored_in_batches(monkeypatch):
    monkeypatch.setattr(scorer, "BATCH_SIZE", 2)
    timings = {}
    rows = scorer.score_images([png(0), png(255), png(0), png(255), png(0)], timings)
    assert [row["score_0"] for row in rows] == [0.0, 1.0, 0.0, 1.0, 0.0]
    assert timings["decode"] >= 0 and timings["model"] >= 0


def test_the_model_gets_exactly_the_input_of_the_training_preprocessing(monkeypatch):
    # resize on the CPU, ToTensor and Normalize on the device for the whole batch: the same numbers, bit for bit
    training = Compose([Resize(3), ToTensor(), Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])])
    for name, value in zip(("IMAGE_STEPS", "MEAN", "STD"), scorer.split_transform(training)):
        monkeypatch.setattr(scorer, name, value)
    tiles = [webp(30), png(200), webp(255)]
    decoded = torch.stack([scorer.decode(b) for b in tiles])
    assert decoded.dtype == torch.uint8 and decoded.shape == (3, 3, 3, 3)
    expected = torch.stack([training(Image.open(io.BytesIO(b)).convert("RGB")) for b in tiles])
    assert torch.equal(scorer.model_input(decoded), expected)


def test_a_preprocessing_of_another_shape_is_refused_at_startup():
    with pytest.raises(AssertionError, match="unexpected preprocessing"):
        scorer.split_transform(Compose([ToTensor()]))


def test_nothing_is_downloaded_when_no_cell_is_usable(bucket, monkeypatch):
    monkeypatch.setattr(bucket, "cat", lambda paths: pytest.fail("no tile should be downloaded"))
    assert scorer.score_cells(["c"])[0]["status"] == "no_naip_coverage"


def test_a_region_added_while_running_is_found_at_most_once_a_minute(bucket, monkeypatch):
    bucket.put("regions/r2/cells.parquet", cells(("e", "tiles/a.png", True, None)), updated="2026-02-01")
    monkeypatch.setitem(scorer._look, "at", time.monotonic())          # the bucket was just listed
    assert scorer.score_cells(["e"])[0]["status"] == "not_downloaded"
    monkeypatch.setitem(scorer._look, "at", time.monotonic() - 61)     # a minute later it looks again
    assert scorer.score_cells(["e"])[0]["status"] == "ok"


def test_the_service_refuses_to_start_without_dataset_cells(monkeypatch):
    monkeypatch.setattr(scorer, "FS", Bucket())
    with pytest.raises(AssertionError, match="no cells found"):
        scorer.load_index()
