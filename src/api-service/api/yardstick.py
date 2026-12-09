"""What "good" and "poor" are measured against, for live and precomputed scores alike: the model's own predictions on
its training places. Every training run writes them next to the model, in
gs://<bucket>/results/<training_id>/final/<model_run_id>/predictions.parquet (validation cells) and
predictions_train.parquet (training cells): about 21,000 cells from 25 places in 6 states for the current model.

The yardstick belongs to the model, not to a place. So it exists as soon as training ends, needs no cell scored in
advance, does not depend on states, regions or the ride, and works anywhere in the country. A cell's colour then depends
only on its own scores and the preference: the same street has the same colour in every ride, and each batch of live
scores is coloured as soon as it comes back (docs/routing/baseline-experiment.md).

The model is the one in data/baselines/manifest.json, which src/deployment checks against the Model Service's /health.
YARDSTICK_FILE=<parquet> reads the yardstick from that one file instead (tests, local runs).
"""
import json
import os
import threading
from io import BytesIO
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.auth.exceptions import GoogleAuthError

from api import regions
from api.logging import log_event
from api.schemas import DIMENSION_NAMES

MANIFEST = json.loads((Path(__file__).resolve().parents[1] / "data" / "baselines" / "manifest.json").read_text())
FILES = ("predictions.parquet", "predictions_train.parquet")     # the second is optional: newer runs write only the first
MIN_CELLS = 500                                                   # fewer would not give a stable scale

_lock = threading.Lock()
_loaded: np.ndarray | None = None


class YardstickError(RuntimeError):
    pass


def location() -> str:
    """Where the yardstick of the current model is read from (for logs and error messages)."""
    if os.getenv("YARDSTICK_FILE"):
        return os.environ["YARDSTICK_FILE"]
    return f"results/{MANIFEST['training_id']}/final/{MANIFEST['model_run_id']}/"


def _read(name: str) -> bytes | None:
    if os.getenv("YARDSTICK_FILE"):
        return Path(os.environ["YARDSTICK_FILE"]).read_bytes() if name == FILES[0] else None
    try:
        return regions._bucket().blob(location() + name).download_as_bytes(timeout=120)
    except NotFound:
        return None


def _matrix(data: bytes, name: str) -> np.ndarray:
    file = pq.ParquetFile(BytesIO(data))
    if missing := [d for d in DIMENSION_NAMES if d not in file.schema_arrow.names]:
        raise YardstickError(f"{location()}{name} has no column {missing[0]}: the yardstick needs the model's predictions "
                             "of the same 15 scores the Model Service returns")
    t = file.read(columns=list(DIMENSION_NAMES))
    return np.array([t[d].to_numpy(zero_copy_only=False) for d in DIMENSION_NAMES], float).T


def current() -> np.ndarray:
    """(cells, 15) raw scores in DIMENSION_NAMES order, read once per process. A failed read is tried again next time."""
    global _loaded
    with _lock:
        if _loaded is not None:
            return _loaded
        try:
            parts = [_matrix(data, name) for name in FILES if (data := _read(name)) is not None]
        except (GoogleAPIError, GoogleAuthError, OSError) as exc:
            raise YardstickError(f"Unable to read the yardstick of model {MANIFEST['model_run_id']} from {location()}") from exc
        if not parts:
            raise YardstickError(f"Model {MANIFEST['model_run_id']} has no {FILES[0]} in {location()}")
        X = np.vstack(parts)
        X = X[~np.isnan(X).any(axis=1)]
        if len(X) < MIN_CELLS:
            raise YardstickError(f"The yardstick of model {MANIFEST['model_run_id']} has only {len(X)} cells (at least {MIN_CELLS})")
        log_event("yardstick_loaded", "Loaded the model's yardstick", model_run_id=MANIFEST["model_run_id"], cells=len(X))
        _loaded = X
        return X


def clear() -> None:
    global _loaded
    with _lock:
        _loaded = None
