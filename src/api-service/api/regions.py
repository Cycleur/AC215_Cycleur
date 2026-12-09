"""The areas the app serves. Each is a folder made by src/region-builder in gs://<bucket>/regions/<region>/; the API reads
its region.json (box, name, time zone) and, for a whole state, outline.json (the shape the map draws instead of the box). Rides are routed, and scores computed in advance read, on the region's state network
(api/network.py), which lists the regions it serves: the region's own graph/, cells.parquet and scores/ are not read by
the API (regression/ still reads scores/ to compare baselines). REGIONS_ROOT=<folder> reads the same layout from disk
instead (tests).
"""
import json
import os
import re
import threading
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.auth.exceptions import GoogleAuthError
from google.cloud import storage

from api.schemas import DIMENSION_NAMES

ROOT = os.getenv("REGIONS_ROOT")
# The model whose precomputed scores are used: the one the Model Service runs (src/deployment checks that they match)
MODEL_RUN_ID = json.loads((Path(__file__).resolve().parents[1] / "data" / "baselines" / "manifest.json").read_text())["model_run_id"]
_lock = threading.Lock()


class UnknownRegionError(ValueError):
    pass


class RegionLoadError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _client(factory, project, credentials):
    """One storage client per process (and per settings): a new client would look up its credentials and open its
    connections again for every file. Shared by the threads that read tiles at the same time."""
    # Local storage access can use a different account; cloud deployments retain ADC.
    return factory.from_service_account_json(credentials, project=project) if credentials else factory(project=project)


def _bucket():
    client = _client(storage.Client, os.getenv("GCP_PROJECT") or None, os.getenv("GREENPATH_STORAGE_CREDENTIALS"))
    return client.bucket(os.getenv("GREENPATH_BUCKET", "ac215-notebook"))


def read(region_id: str, rel: str) -> bytes:
    """One file of a region. UnknownRegionError when the region or the file does not exist."""
    if not re.fullmatch(r"[a-z0-9_]+", region_id):
        raise UnknownRegionError(f"Invalid region: {region_id}")
    try:
        if ROOT:
            return (Path(ROOT) / region_id / rel).read_bytes()
        return _bucket().blob(f"regions/{region_id}/{rel}").download_as_bytes(timeout=120)
    except (FileNotFoundError, NotFound) as exc:
        raise UnknownRegionError(f"No {rel} for region {region_id}") from exc
    except (GoogleAPIError, GoogleAuthError, OSError) as exc:
        raise RegionLoadError(f"Unable to read {rel} of region {region_id}") from exc


def arrow(region_id: str, rel: str, columns=None):
    """A Parquet file of the region as a pyarrow Table (columns stay arrays: no Python object per row). Of `columns`,
    those the file has (older files lack some)."""
    file = pq.ParquetFile(BytesIO(read(region_id, rel)))
    return file.read(columns=None if columns is None else [c for c in columns if c in file.schema_arrow.names])


def table(region_id: str, rel: str, columns=None) -> dict:
    return arrow(region_id, rel, columns).to_pydict()


@lru_cache(maxsize=32)
def info(region_id: str) -> dict:
    """region.json: bbox [west, south, east, north], name, timezone, counts."""
    return json.loads(read(region_id, "region.json"))


@lru_cache(maxsize=32)
def outline(region_id: str) -> dict | None:
    """outline.json: the region's shape, a GeoJSON MultiPolygon (lon, lat) of about 30 KB for a state (region-builder's
    outline.py); None for a region made from a box, which the map draws as its box."""
    try:
        return json.loads(read(region_id, "outline.json"))
    except UnknownRegionError:
        return None


def list_regions(names) -> list[dict]:
    """These regions (the ones the networks serve, network.served()) for the map: id, name, box, time zone, outline."""
    return [{"region_id": name, **{k: info(name).get(k) for k in ("name", "bbox", "timezone")}, "outline": outline(name)}
            for name in sorted(names)]


@lru_cache(maxsize=4)
def _scores(region_id: str):
    try:
        t = table(region_id, f"scores/{MODEL_RUN_ID}.parquet")
    except UnknownRegionError:
        return None                                   # not scored by this model (yet)
    return {h: i for i, h in enumerate(t["h3_index"])}, np.array([t[name] for name in DIMENSION_NAMES], float).T


def scores(region_id: str):
    """({cell: row}, matrix of the 15 scores in DIMENSION_NAMES order) computed in advance, or None."""
    with _lock:
        return _scores(region_id)


def baseline(region_id: str) -> np.ndarray | None:
    """(cells, 15) raw scores of the whole region in DIMENSION_NAMES order; None when the region has no scores for the
    current model. The app measures against the model's yardstick (api/yardstick.py), not this: it is kept for
    regression/baseline_experiment.py, which compares the two.
    """
    try:
        found = scores(region_id)
    except (UnknownRegionError, RegionLoadError):
        return None
    if found is None:
        return None
    X = found[1]
    return X[~np.isnan(X).any(axis=1)]
