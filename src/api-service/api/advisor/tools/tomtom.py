"""Client for TomTom's live traffic: the speed on the road nearest a point (Traffic API, Flow Segment Data) and the
incidents inside a box (Incident Details). Needs TOMTOM_API_KEY; the free plan has a monthly quota per API.

Flow Segment Data takes the key only in the query string, so the URL must never be logged (see _HideKey)."""
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import httpx

FLOW_URL = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/18/json"
INCIDENTS_URL = "https://api.tomtom.com/maps/orbis/traffic/incidents/details"
FIELDS = "incidents(geometry(type,coordinates),properties(iconCategory,magnitudeOfDelay,from,to,roadNumbers,events(description)))"
TIMEOUT_S = 4
BUDGET_S = 7            # no new request is started after this: the tool has 10 s in all
WORKERS = 5             # requests at once
CACHE_S = 120           # a follow-up question about the same route does not spend the quota again


class _HideKey(logging.Filter):
    """Masks the API key in the request URLs that httpx logs at INFO level."""

    def filter(self, record):
        message = record.getMessage()
        if "key=" in message:
            record.msg, record.args = re.sub(r"key=[^&\s\"']+", "key=***", message), ()
        return True


logging.getLogger("httpx").addFilter(_HideKey())


def api_key() -> str:
    return os.getenv("TOMTOM_API_KEY", "").strip()


def flow(lat: float, lon: float) -> dict | None:
    """The `flowSegmentData` object of the road nearest the point, or None when TomTom has no road there."""
    response = httpx.get(FLOW_URL, timeout=TIMEOUT_S,
                         params={"key": api_key(), "point": f"{lat:.5f},{lon:.5f}", "unit": "kmph"})
    if response.status_code == 400 and "too far" in response.text:      # no road with traffic data near this point
        return None
    response.raise_for_status()
    return response.json()["flowSegmentData"]


def incidents(box: tuple[float, float, float, float]) -> list[dict]:
    """Present incidents in the box (min lon, min lat, max lon, max lat)."""
    response = httpx.get(INCIDENTS_URL, timeout=TIMEOUT_S,
                         params={"apiVersion": 2, "bbox": ",".join(f"{v:.5f}" for v in box), "timeValidity": "present"},
                         headers={"TomTom-Api-Key": api_key(), "Attributes": FIELDS, "Accept-Language": "en-US"})
    response.raise_for_status()
    return response.json()["incidents"]


def _attempt(call, *args) -> tuple[object, Exception | None]:
    try:
        return call(*args), None
    except Exception as error:      # reported by the caller, by type and status only
        return None, error


@lru_cache(maxsize=32)
def fetch(points: tuple[tuple[float, float], ...], box: tuple[float, float, float, float], bucket: int):
    """Flow at each (lat, lon) and the incidents in the box, asked together.

    Returns (flows, flow_errors, found, incident_error): flows has one entry per point (None: no data or failed) and found
    is None when the incidents could not be had. Raises when nothing at all came back, so that is not cached."""
    stop = time.monotonic() + BUDGET_S

    def one(point):
        if time.monotonic() > stop:
            return None, TimeoutError()
        return _attempt(flow, *point)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        reports = pool.submit(_attempt, incidents, box)
        answers = list(pool.map(one, points))
    found, incident_error = reports.result()
    errors = [error for _, error in answers if error]
    if incident_error and len(errors) == len(points):
        raise errors[0]
    return [value for value, _ in answers], errors, found, incident_error


def now_bucket() -> int:
    return int(time.time() // CACHE_S)
