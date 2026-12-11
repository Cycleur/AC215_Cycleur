"""Find places by name inside one region or several, so the start and the destination can be typed. A point near which
the rider is looking (a point already set, or the middle of the map) ranks the places near it first.

The search is TomTom's Search API (fuzzy search with typeahead) when TOMTOM_API_KEY is set: places, streets and house
numbers, typically in a fifth of a second. Its key goes only in the query string, so the URL must never be logged
(advisor/tools/tomtom.py hides it in httpx's log). Without a key, or when TomTom fails, the search is Photon
(https://photon.komoot.io, OpenStreetMap data, no key; "please be fair", no availability promise: it answers 503 at
times); GEOCODER_URL points at another Photon server. Answers are cached and requests to Photon are spaced out."""
import os
import re
import threading
import time
from functools import lru_cache
from urllib.parse import quote

import httpx

from api import network, regions, road_graph
from api.advisor.tools import tomtom

TOMTOM_URL = "https://api.tomtom.com/search/2/search/{}.json"
PHOTON_URL = "https://photon.komoot.io/api/"
TIMEOUT_S = 6
TOMTOM_TIMEOUT_S = 4     # then Photon still has its own TIMEOUT_S
MIN_GAP_S = 0.5          # between two requests to Photon from this process
ASKED = 15               # results asked for: some fall outside the region or repeat a place
LIMIT = 5
USER_AGENT = "Cycleur-course-project"
ZIP = re.compile(r"\s+\d{5}(-\d{4})?$")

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


def _inside(lon: float, lat: float, boxes: tuple) -> bool:
    return any(box[0] <= lon <= box[2] and box[1] <= lat <= box[3] for box in boxes)


def _around(boxes: tuple) -> tuple[float, float, float, float]:
    """The box around all the boxes: one search over it, then only the places inside one of them are kept."""
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def _place(name: str, detail: str, lat: float, lon: float) -> dict:
    return {"name": name[:120], "detail": detail[:160], "lat": round(lat, 6), "lon": round(lon, 6)}


def _tomtom_place(result: dict, boxes: tuple) -> dict | None:
    """A TomTom result as a place: a point of interest by its name, with its street and town; anything else (a house
    number, a street, a crossing, a town or a neighbourhood) by the first part of its address, with the rest of it."""
    try:
        lat, lon = float(result["position"]["lat"]), float(result["position"]["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not _inside(lon, lat, boxes):
        return None
    address = result.get("address") or {}
    parts = [p.strip() for p in str(address.get("freeformAddress") or "").split(",") if p.strip()]
    poi = str((result.get("poi") or {}).get("name") or "").strip()
    if poi:
        street = " ".join(str(address[k]) for k in ("streetNumber", "streetName") if address.get(k))
        detail = ", ".join(p for p in (street, str(address.get("municipality") or "")) if p)
        return _place(poi, detail, lat, lon)
    if not parts:
        return None
    return _place(parts[0], ", ".join(ZIP.sub("", p) for p in parts[1:]), lat, lon)


def _tomtom(query: str, boxes: tuple, near: tuple | None) -> list[dict]:
    west, south, east, north = _around(boxes)
    params = {"key": tomtom.api_key(), "limit": ASKED, "typeahead": "true", "language": "en-US",
              "topLeft": f"{north:.5f},{west:.5f}", "btmRight": f"{south:.5f},{east:.5f}"}
    if near:
        params |= {"lat": near[0], "lon": near[1]}       # ranks the places near it first (a bias, not a limit)
    response = httpx.get(TOMTOM_URL.format(quote(query, safe="")), timeout=TOMTOM_TIMEOUT_S, params=params)
    response.raise_for_status()
    return [place for result in response.json()["results"] if (place := _tomtom_place(result, boxes))]


def _photon_place(feature: dict, boxes: tuple) -> dict | None:
    properties = feature.get("properties") or {}
    try:
        lon, lat = (float(v) for v in feature["geometry"]["coordinates"])
    except (KeyError, TypeError, ValueError):
        return None
    if not _inside(lon, lat, boxes):
        return None
    street = " ".join(str(properties[k]) for k in ("housenumber", "street") if properties.get(k))
    name = str(properties.get("name") or street).strip()
    if not name:
        return None
    detail = ", ".join(part for part in (street if street != name else "", str(properties.get("city") or "")) if part)
    return _place(name, detail, lat, lon)


def _photon(query: str, boxes: tuple, near: tuple | None) -> list[dict]:
    with _lock:
        wait = _last[0] + MIN_GAP_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
    params = {"q": query, "limit": ASKED, "lang": "en", "bbox": ",".join(f"{v:.5f}" for v in _around(boxes))}
    if near:
        params |= {"lat": near[0], "lon": near[1]}       # ranks the places near it first
    response = httpx.get(os.getenv("GEOCODER_URL", PHOTON_URL), timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT},
                         params=params)
    response.raise_for_status()
    return [place for feature in response.json()["features"] if (place := _photon_place(feature, boxes))]


def near_point(lat: float, lon: float) -> tuple[float, float]:
    """The point to rank places near, to about 100 m: close enough to rank by, and nearby searches share the cache."""
    return round(lat, 3), round(lon, 3)


@lru_cache(maxsize=256)      # a failed search raises, so it is not cached
def search(region_ids: tuple[str, ...], query: str, near: tuple[float, float] | None = None) -> tuple[str, tuple]:
    """Places inside any of the regions, those near `near` (lat, lon) first when given: (the service that answered,
    "tomtom" or "photon", up to LIMIT places without repeats)."""
    boxes = tuple(area(region_id) for region_id in region_ids)
    found, source = None, "tomtom"
    if tomtom.api_key():
        try:
            found = _tomtom(query, boxes, near)
        except Exception:           # network, HTTP status (quota, key) or an unexpected body: Photon instead
            found = None
    if found is None:
        source = "photon"
        try:
            found = _photon(query, boxes, near)
        except Exception as error:
            raise PlaceSearchError("Place search is unavailable. Tap the map instead.") from error
    places, seen = [], set()
    for place in found:
        if (key := (place["name"].lower(), place["detail"].lower())) not in seen:
            seen.add(key)
            places.append(place)
    return source, tuple(places[:LIMIT])
