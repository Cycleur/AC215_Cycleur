"""The areas the app serves. Each is a folder made by src/region-builder in gs://<bucket>/regions/<region>/:
region.json (box, name, time zone), cells.parquet (the H3 cells), graph/ (the road graph) and scores/<model_run_id>.parquet
(every cell scored in advance). A region is read on first use and kept in memory; a rebuilt region is read again after a
restart. REGIONS_ROOT=<folder> reads the same layout from disk instead (tests).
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

from api.schemas import DIMENSION_NAMES, TileScore

ROOT = os.getenv("REGIONS_ROOT")
# The model whose precomputed scores are used: the one the Model Service runs (src/deployment checks that they match)
MODEL_RUN_ID = json.loads((Path(__file__).resolve().parents[1] / "data" / "baselines" / "manifest.json").read_text())["model_run_id"]
_lock = threading.Lock()


class UnknownRegionError(ValueError):
    pass


class RegionLoadError(RuntimeError):
    pass


def _bucket():
    project = os.getenv("GCP_PROJECT") or None
    credentials = os.getenv("GREENPATH_STORAGE_CREDENTIALS")
    # Local storage access can use a different account; cloud deployments retain ADC.
    client = (storage.Client.from_service_account_json(credentials, project=project) if credentials
              else storage.Client(project=project))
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


def list_regions() -> list[dict]:
    """Every finished region (it has cells.parquet), for the map."""
    if ROOT:
        names = [p.parent.name for p in Path(ROOT).glob("*/cells.parquet")]
    else:
        try:
            names = [b.name.split("/")[1] for b in _bucket().list_blobs(prefix="regions/", match_glob="regions/*/cells.parquet")]
        except (GoogleAPIError, GoogleAuthError, OSError) as exc:
            raise RegionLoadError("Unable to list supported regions. Check API storage credentials and bucket access.") from exc
    return [{"region_id": name, **{k: info(name).get(k) for k in ("name", "bbox", "timezone")}} for name in sorted(names)]


@lru_cache(maxsize=8)
def _cells(region_id: str) -> tuple[str, ...]:
    return tuple(table(region_id, "cells.parquet", ["h3_index"])["h3_index"])


def cells(region_id: str) -> tuple[str, ...]:
    """The H3 cells of the region (with or without a usable aerial tile)."""
    with _lock:
        return _cells(region_id)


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


def precomputed(region_id: str, cell_ids) -> list[TileScore]:
    """The precomputed scores of those cells that have one."""
    found = scores(region_id)
    if found is None:
        return []
    row, X = found
    return [TileScore(h3_index=c, scores=dict(zip(DIMENSION_NAMES, X[row[c]].tolist()))) for c in cell_ids if c in row]


def baseline(region_id: str) -> np.ndarray | None:
    """The area baseline: (cells, 15) raw scores of the whole region in DIMENSION_NAMES order, the fixed yardstick for
    route matching; None when the region has no scores for the current model.

    Standardizing a cell against the whole area (instead of only the cells of one request) makes its match value depend
    only on its own scores and the preference, so colours do not shift while predictions arrive batch by batch.
    """
    try:
        found = scores(region_id)
    except (UnknownRegionError, RegionLoadError):
        return None
    if found is None:
        return None
    X = found[1]
    return X[~np.isnan(X).any(axis=1)]
