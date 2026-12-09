"""The model's yardstick (api/yardstick.py): read once from the training run's predictions, the same for every ride."""
from io import BytesIO

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api import yardstick
from api.schemas import DIMENSION_NAMES


@pytest.fixture(autouse=True)
def fresh():
    yardstick.clear()
    yield
    yardstick.clear()


def predictions(rows: int, value: float = 0.5, drop: str | None = None) -> bytes:
    """A predictions file like a training run writes: the 15 scores, a cell_id, and columns the yardstick does not use."""
    columns = {d: np.full(rows, value) for d in DIMENSION_NAMES if d != drop}
    columns |= {"cell_id": [f"place_{i}" for i in range(rows)], "aerial__tree_canopy": np.zeros(rows)}
    out = BytesIO()
    pq.write_table(pa.table(columns), out)
    return out.getvalue()


@pytest.fixture
def bucket(monkeypatch):
    """The training run's folder in the bucket, as {file name: bytes}; a missing file is not there."""
    files = {}
    monkeypatch.delenv("YARDSTICK_FILE", raising=False)
    monkeypatch.setattr(yardstick, "_read", lambda name: files.get(name))
    return files


def test_the_yardstick_is_read_once_from_the_file_given():
    X = yardstick.current()
    assert X.shape == (1000, len(DIMENSION_NAMES)) and np.isfinite(X).all()
    assert yardstick.current() is X


def test_the_validation_and_training_predictions_are_one_yardstick(bucket):
    bucket["predictions.parquet"] = predictions(600, 0.2)
    bucket["predictions_train.parquet"] = predictions(400, 0.8)
    X = yardstick.current()
    assert X.shape == (1000, 15) and np.isclose(X.mean(), 0.44)


def test_a_run_with_only_validation_predictions_is_enough(bucket):
    bucket["predictions.parquet"] = predictions(yardstick.MIN_CELLS)
    assert yardstick.current().shape == (yardstick.MIN_CELLS, 15)


def test_the_yardstick_of_the_model_in_the_manifest_is_read_from_its_training_run(monkeypatch):
    monkeypatch.delenv("YARDSTICK_FILE", raising=False)
    manifest = yardstick.MANIFEST
    assert yardstick.location() == f"results/{manifest['training_id']}/final/{manifest['model_run_id']}/"


@pytest.mark.parametrize("files, message", [
    ({}, "has no predictions.parquet"),
    ({"predictions.parquet": predictions(1000, drop="water_access")}, "has no column water_access"),
    ({"predictions.parquet": predictions(yardstick.MIN_CELLS - 1)}, f"has only {yardstick.MIN_CELLS - 1} cells"),
], ids=["no file", "other scores", "too few cells"])
def test_a_yardstick_that_cannot_be_used_is_an_error_and_is_read_again_next_time(bucket, files, message):
    bucket.update(files)
    with pytest.raises(yardstick.YardstickError, match=message):
        yardstick.current()
    bucket.clear()
    bucket["predictions.parquet"] = predictions(1000)
    assert yardstick.current().shape == (1000, 15)                 # nothing wrong was kept
