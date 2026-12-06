"""Find places by name inside one region, so the start and the destination can be typed.

The search is Photon (https://photon.komoot.io, OpenStreetMap data, no key; "please be fair", no availability promise).
GEOCODER_URL points at another Photon server. Answers are cached and requests to the public server are spaced out."""
import os
import threading
import time
from functools import lru_cache

import httpx

from api import network, regions, road_graph

PHOTON_URL = "https://photon.komoot.io/api/"
TIMEOUT_S = 6
MIN_GAP_S = 0.5          # between two requests from this process
LIMIT = 5
USER_AGENT = "Cycleur-course-project"

_lock = threading.Lock()
_last = [0.0]


class PlaceSearchError(RuntimeError):
    pass


def area(region_id: str) -> tuple[float, float, float, float]:
    """(west, south, east, north) of a region a network serves: its box in region.json, with the margin region-builder
    cropped around it. UnknownGraphError for any other region."""
    network.serving(region_id)
    try:
        info = regions.info(region_id)
    except regions.UnknownRegionError as exc:
        raise road_graph.UnknownGraphError(f"No region.json for region: {region_id}") from exc
    west, south, east, north = (float(v) for v in info["bbox"])
    margin = float(info.get("margin") or 0)
    return west - margin, south - margin, east + margin, north + margin


def _request(query: str, box: tuple) -> dict:
    with _lock:
        wait = _last[0] + MIN_GAP_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
    response = httpx.get(os.getenv("GEOCODER_URL", PHOTON_URL), timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT},
                         params={"q": query, "limit": 15, "lang": "en", "bbox": ",".join(f"{v:.5f}" for v in box)})
    response.raise_for_status()
    return response.json()


def _place(feature: dict, box: tuple) -> dict | None:
    properties = feature.get("properties") or {}
    try:
        lon, lat = (float(v) for v in feature["geometry"]["coordinates"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (box[0] <= lon <= box[2] and box[1] <= lat <= box[3]):
        return None
    street = " ".join(str(properties[k]) for k in ("housenumber", "street") if properties.get(k))
    name = str(properties.get("name") or street).strip()
    if not name:
        return None
    detail = ", ".join(part for part in (street if street != name else "", str(properties.get("city") or "")) if part)
    return {"name": name[:120], "detail": detail[:160], "lat": round(lat, 6), "lon": round(lon, 6)}


@lru_cache(maxsize=256)      # a failed search raises, so it is not cached
def search(region_id: str, query: str) -> tuple:
    box = area(region_id)
    try:
        features = _request(query, box)["features"]
    except Exception as error:      # network, HTTP status or an unexpected body
        raise PlaceSearchError("Place search is unavailable. Tap the map instead.") from error
    found, seen = [], set()
    for feature in features:
        place = _place(feature, box)
        if place and (key := (place["name"].lower(), place["detail"].lower())) not in seen:
            seen.add(key)
            found.append(place)
    return tuple(found[:LIMIT])
