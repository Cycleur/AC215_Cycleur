"""Place search for the start and destination fields, and names for points tapped on the map.
Google Places is the main source; TomTom is the fallback when Google fails."""
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import quote

import google.auth
import google.auth.transport.requests
import httpx

from api import network, regions, road_graph
from api.advisor.tools import tomtom
from api.logging import log_event

AUTOCOMPLETE_URL = "https://places.googleapis.com/v1/places:autocomplete"
DETAILS_URL = "https://places.googleapis.com/v1/places/{}"
TOMTOM_URL = "https://api.tomtom.com/search/2/search/{}.json"
NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
TOMTOM_REVERSE_URL = "https://api.tomtom.com/search/2/reverseGeocode/{:.6f},{:.6f}.json"
NAME_RADIUS_M = 40.0     # a place within this distance names a tapped point
GOOGLE_TIMEOUT_S = 4     # per request
TOMTOM_TIMEOUT_S = 4
BIAS_RADIUS_M = 50000.0  # largest bias circle Autocomplete accepts
ASKED = 15               # more than LIMIT, since some TomTom results fall outside the regions or repeat
LIMIT = 5
ZIP = re.compile(r"\s+\d{5}(-\d{4})?$")
COUNTRY = re.compile(r",\s*(USA|United States)$")
COUNTRY_CODE = "US"      # all our roads are there, while the box around the whole country also holds Toronto

_lock = threading.Lock()
_credentials = [None]


class PlaceSearchError(RuntimeError):
    pass


def area(region_id: str) -> tuple[float, float, float, float]:
    """Bounding box (west, south, east, north) of a served region, margin included."""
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
    """One box covering all the regions. Results are filtered back to the individual boxes afterwards."""
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def _place(name: str, detail: str, lat: float, lon: float) -> dict:
    return {"name": name[:120], "detail": detail[:160], "lat": round(lat, 6), "lon": round(lon, 6)}


def _tomtom_place(result: dict, boxes: tuple) -> dict | None:
    """Convert a TomTom result to a place, or None if it lies outside the regions.
    A point of interest is shown by name with its street and town; any other result is split from its address."""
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
    # The TomTom key travels in the query string, so never log this URL.
    west, south, east, north = _around(boxes)
    params = {"key": tomtom.api_key(), "limit": ASKED, "typeahead": "true", "language": "en-US", "countrySet": COUNTRY_CODE,
              "topLeft": f"{north:.5f},{west:.5f}", "btmRight": f"{south:.5f},{east:.5f}"}
    if near:
        params |= {"lat": near[0], "lon": near[1]}       # ranks nearby places first, without excluding others
    response = httpx.get(TOMTOM_URL.format(quote(query, safe="")), timeout=TOMTOM_TIMEOUT_S, params=params)
    response.raise_for_status()
    return [place for result in response.json()["results"] if (place := _tomtom_place(result, boxes))]


def _google_headers(fields: str) -> dict:
    """Headers for the service's own Google credentials, billed to GCP_PROJECT, so no API key is needed."""
    project = os.environ.get("GCP_PROJECT")
    if not project:
        raise RuntimeError("GCP_PROJECT is not set")
    with _lock:
        if _credentials[0] is None:
            _credentials[0], _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not _credentials[0].valid:
            _credentials[0].refresh(google.auth.transport.requests.Request())
        token = _credentials[0].token
    return {"Authorization": f"Bearer {token}", "X-Goog-User-Project": project, "X-Goog-FieldMask": fields}


def _google(query: str, boxes: tuple, near: tuple | None) -> list[dict]:
    west, south, east, north = _around(boxes)
    body = {"input": query, "languageCode": "en", "includedRegionCodes": [COUNTRY_CODE.lower()]}
    if near:     # Autocomplete takes a bias or a restriction, not both, so the boxes are checked afterwards
        body["locationBias"] = {"circle": {"center": {"latitude": near[0], "longitude": near[1]}, "radius": BIAS_RADIUS_M}}
    else:
        body["locationRestriction"] = {"rectangle": {"low": {"latitude": south, "longitude": west},
                                                     "high": {"latitude": north, "longitude": east}}}
    response = httpx.post(AUTOCOMPLETE_URL, json=body, timeout=GOOGLE_TIMEOUT_S,
                          headers=_google_headers("suggestions.placePrediction.placeId,suggestions.placePrediction.structuredFormat"))
    response.raise_for_status()
    predictions = [s["placePrediction"] for s in response.json().get("suggestions", []) if s.get("placePrediction")]
    if not predictions:
        return []
    headers = _google_headers("location")     # location only keeps Place Details at the Essentials price

    # Autocomplete returns names without coordinates, so look up each place's location in parallel.
    # A failed lookup drops that place; the search only fails if every lookup fails.
    def located(prediction: dict) -> dict | None:
        response = httpx.get(DETAILS_URL.format(quote(prediction["placeId"], safe="")), timeout=GOOGLE_TIMEOUT_S, headers=headers)
        response.raise_for_status()
        location = response.json().get("location") or {}
        lat, lon = location.get("latitude"), location.get("longitude")
        if lat is None or lon is None or not _inside(lon, lat, boxes):
            return None
        text = prediction.get("structuredFormat") or {}
        name = str((text.get("mainText") or {}).get("text") or "").strip()
        detail = COUNTRY.sub("", str((text.get("secondaryText") or {}).get("text") or "").strip())
        return _place(name, ZIP.sub("", detail), lat, lon) if name else None

    def attempt(prediction: dict):
        try:
            return located(prediction)
        except Exception as error:
            return error

    with ThreadPoolExecutor(max_workers=len(predictions[:LIMIT])) as pool:
        answers = list(pool.map(attempt, predictions[:LIMIT]))
    errors = [a for a in answers if isinstance(a, Exception)]
    if errors and len(errors) == len(answers):
        raise errors[0]
    return [a for a in answers if a and not isinstance(a, Exception)]


def near_point(lat: float, lon: float) -> tuple[float, float]:
    """Round the point to rank by to about 100 m, so nearby searches share the cache."""
    return round(lat, 3), round(lon, 3)


def _failed(service: str, error: Exception) -> None:
    """Log a failed service call. The rider's query is never logged."""
    status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
    log_event("place_search_failed", "A place search service failed", severity="WARNING", service=service,
              error_type=type(error).__name__, status_code=status)


@lru_cache(maxsize=256)      # a failed search raises, so it is not cached
def search(region_ids: tuple[str, ...], query: str, near: tuple[float, float] | None = None) -> tuple[str, tuple]:
    """Up to LIMIT distinct places inside any of the regions, those near `near` (lat, lon) first.
    Returns (source, places), where source is "google" or "tomtom"."""
    boxes = tuple(area(region_id) for region_id in region_ids)
    found, source = None, "google"
    if os.getenv("GOOGLE_PLACES", "on") != "off":
        try:
            found = _google(query, boxes, near)
        except Exception as error:      # credentials, network, quota or API not enabled, or an unexpected body
            _failed("google", error)
    if found is None and tomtom.api_key():
        source = "tomtom"
        try:
            found = _tomtom(query, boxes, near)
        except Exception as error:
            _failed("tomtom", error)
    if found is None:
        raise PlaceSearchError("Place search is unavailable. Tap the map instead.")
    places, seen = [], set()
    for place in found:
        if (key := (place["name"].lower(), place["detail"].lower())) not in seen:
            seen.add(key)
            places.append(place)
    return source, tuple(places[:LIMIT])


# Naming a point tapped on the map.

class _NoAnswer(Exception):
    """Neither service answered. Raised so the result is not cached and the next tap asks again."""


def _google_name(lat: float, lon: float) -> dict | None:
    body = {"maxResultCount": 1, "rankPreference": "DISTANCE", "languageCode": "en",
            "locationRestriction": {"circle": {"center": {"latitude": lat, "longitude": lon}, "radius": NAME_RADIUS_M}}}
    response = httpx.post(NEARBY_URL, json=body, timeout=GOOGLE_TIMEOUT_S,
                          headers=_google_headers("places.displayName,places.shortFormattedAddress"))
    response.raise_for_status()
    for place in response.json().get("places") or []:
        name = str((place.get("displayName") or {}).get("text") or "").strip()
        if name:
            detail = COUNTRY.sub("", ZIP.sub("", str(place.get("shortFormattedAddress") or "").strip()))
            return {"name": name[:120], "detail": detail[:160]}
    return None


def _tomtom_name(lat: float, lon: float) -> dict | None:
    params = {"key": tomtom.api_key(), "language": "en-US", "radius": 60}
    response = httpx.get(TOMTOM_REVERSE_URL.format(lat, lon), timeout=TOMTOM_TIMEOUT_S, params=params)
    response.raise_for_status()
    for item in response.json().get("addresses") or []:
        address = item.get("address") or {}
        street = " ".join(str(address[k]) for k in ("streetNumber", "streetName") if address.get(k)).strip()
        parts = [p.strip() for p in str(address.get("freeformAddress") or "").split(",") if p.strip()]
        name = street or (parts[0] if parts else "")
        if name:
            return {"name": name[:120], "detail": str(address.get("municipality") or "")[:160]}
    return None


@lru_cache(maxsize=1024)
def _named(lat: float, lon: float) -> dict | None:
    """Nearest named place from Google, else TomTom's street address there."""
    answered = False
    if os.getenv("GOOGLE_PLACES", "on") != "off":
        try:
            found = _google_name(lat, lon)
            answered = True
            if found:
                return found
        except Exception as error:      # credentials, network, quota or API not enabled, or an unexpected body
            _failed("google", error)
    if tomtom.api_key():
        try:
            found = _tomtom_name(lat, lon)
            answered = True
            if found:
                return found
        except Exception as error:
            _failed("tomtom", error)
    if not answered:
        raise _NoAnswer
    return None


def name_of(lat: float, lon: float) -> dict | None:
    """{name, detail} of the place at a tapped point, or None if nothing is named there or no service answered.
    The point is rounded to about 10 m so nearby taps share the cache."""
    try:
        return _named(round(lat, 4), round(lon, 4))
    except _NoAnswer:
        return None
