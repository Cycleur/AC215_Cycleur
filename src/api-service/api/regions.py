"""The areas the app serves, each a folder made by src/region-builder in gs://<bucket>/regions/<region>/.
The API reads region.json and outline.json here; routing and precomputed scores use the state network (api/network.py).
REGIONS_ROOT=<folder> reads the same layout from disk, for tests.
"""
import json
import os
import re
import threading
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import h3
import numpy as np
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.auth.exceptions import GoogleAuthError
from google.cloud import storage

from api.schemas import DIMENSION_NAMES

ROOT = os.getenv("REGIONS_ROOT")
# Precomputed scores must come from the model the Model Service runs; src/deployment checks that they match.
# MODEL_RUN_ID overrides it only for test data scored by an older model (docker-compose.ci.yml).
MODEL_RUN_ID = os.getenv("MODEL_RUN_ID") or json.loads((Path(__file__).resolve().parents[1] / "data" / "baselines" / "manifest.json").read_text())["model_run_id"]
_lock = threading.Lock()


class UnknownRegionError(ValueError):
    pass


class RegionLoadError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _client(factory, project, credentials):
    """One storage client per process and settings, shared by the threads that read tiles.
    A new client per file would redo the credential lookup and connections every time."""
    # Local storage access can use a different account; cloud deployments retain ADC.
    return factory.from_service_account_json(credentials, project=project) if credentials else factory(project=project)


def _bucket(name: str | None = None):
    client = _client(storage.Client, os.getenv("GCP_PROJECT") or None, os.getenv("GREENPATH_STORAGE_CREDENTIALS"))
    return client.bucket(name or os.getenv("GREENPATH_BUCKET", "ac215-notebook"))


def read(region_id: str, rel: str) -> bytes:
    """One file of a region. UnknownRegionError when the region or the file does not exist. A region made of a whole network
    (region-builder's network-area) is in the network's bucket, when that is another one."""
    if not re.fullmatch(r"[a-z0-9_]+", region_id):
        raise UnknownRegionError(f"Invalid region: {region_id}")
    try:
        if ROOT:
            return (Path(ROOT) / region_id / rel).read_bytes()
        try:
            return _bucket().blob(f"regions/{region_id}/{rel}").download_as_bytes(timeout=120)
        except NotFound:
            if not (elsewhere := os.getenv("NETWORKS_BUCKET")):
                raise
            return _bucket(elsewhere).blob(f"regions/{region_id}/{rel}").download_as_bytes(timeout=120)
    except (FileNotFoundError, NotFound) as exc:
        raise UnknownRegionError(f"No {rel} for region {region_id}") from exc
    except (GoogleAPIError, GoogleAuthError, OSError) as exc:
        raise RegionLoadError(f"Unable to read {rel} of region {region_id}") from exc


def arrow(region_id: str, rel: str, columns=None):
    """A region's Parquet file as a pyarrow Table. Requested columns the file lacks are skipped, since older files miss some."""
    file = pq.ParquetFile(BytesIO(read(region_id, rel)))
    return file.read(columns=None if columns is None else [c for c in columns if c in file.schema_arrow.names])


def table(region_id: str, rel: str, columns=None) -> dict:
    return arrow(region_id, rel, columns).to_pydict()


@lru_cache(maxsize=32)
def info(region_id: str) -> dict:
    """region.json: bbox [west, south, east, north], name, timezone, counts."""
    return json.loads(read(region_id, "region.json"))


@lru_cache(maxsize=32)
def _zones(region_id: str) -> dict:
    """{H3 cell: time zone} of a region that spans several, such as the whole country; empty for one with a single zone."""
    return {cell: zone for zone, cells in (info(region_id).get("timezones") or {}).items() for cell in cells}


def time_zone(region_id: str, lon: float, lat: float) -> str | None:
    """The time zone at this point of the region, or None if unknown."""
    zones = _zones(region_id)
    if not zones:
        return info(region_id).get("timezone")
    return zones.get(h3.latlng_to_cell(lat, lon, h3.get_resolution(next(iter(zones)))))


@lru_cache(maxsize=32)
def outline(region_id: str) -> dict | None:
    """The region's GeoJSON MultiPolygon outline, about 30 KB for a state, or None for a region made from a box."""
    try:
        return json.loads(read(region_id, "outline.json"))
    except UnknownRegionError:
        return None


def list_regions(names) -> list[dict]:
    """Map entries for these regions, usually network.served(): id, name, box, time zone and outline."""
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
    """Precomputed scores as ({cell: row}, matrix in DIMENSION_NAMES order), or None."""
    with _lock:
        return _scores(region_id)


def baseline(region_id: str) -> np.ndarray | None:
    """Raw scores of the whole region, (cells, 15), or None if the current model has not scored it.
    The app uses the yardstick instead; this is kept for regression/baseline_experiment.py, which compares the two.
    """
    try:
        found = scores(region_id)
    except (UnknownRegionError, RegionLoadError):
        return None
    if found is None:
        return None
    X = found[1]
    return X[~np.isnan(X).any(axis=1)]
