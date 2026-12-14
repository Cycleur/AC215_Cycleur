"""Find places by name inside one region or several, so the start and the destination can be typed. A point near which
the rider is looking (a point already set, or the middle of the map) ranks the places near it first.

The search is Google's Places API (New): Autocomplete for the names, then Place Details for the location of each
(field mask "location" only, the Essentials price). It is called with the API's own Google credentials (Workload
Identity on GKE, application default credentials elsewhere) on the GCP_PROJECT quota project, so there is no key to keep.
Places are shown with "Google Maps" under the list (the attribution its policies ask for off a Google map).

When Google fails (an error status, a timeout, no credentials) the search is TomTom's Search API, when TOMTOM_API_KEY is
set; its key goes only in the query string, so the URL must never be logged (advisor/tools/tomtom.py hides it in httpx's
log). Its free plan is small (2,500 searches a month) and the traffic tool uses the same key.

There is no keyless service any more: Photon (photon.komoot.io) refused the cluster's one outgoing address after a few
requests at once (December 2026), so every rider's search failed. Every failure is logged (place_search_failed), never
with what the rider typed. Answers are cached in each process.

A point tapped on the map is named the same way (name_of): the nearest place within NAME_RADIUS_M (Places API Nearby
Search, ranked by distance), else TomTom's address there (its street); with neither, the map shows a dropped pin."""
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
NAME_RADIUS_M = 40.0     # a place this close to a tapped point names it
GOOGLE_TIMEOUT_S = 4     # each request; then TomTom has its own
TOMTOM_TIMEOUT_S = 4
BIAS_RADIUS_M = 50000.0  # the largest circle Autocomplete takes as a bias, around the point the rider looks at
ASKED = 15               # TomTom results asked for: some fall outside the region or repeat a place
LIMIT = 5
ZIP = re.compile(r"\s+\d{5}(-\d{4})?$")
COUNTRY = re.compile(r",\s*(USA|United States)$")

_lock = threading.Lock()
_credentials = [None]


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


def _google_headers(fields: str) -> dict:
    """The API's own Google credentials, refreshed when they expire, on the project's quota."""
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
    body = {"input": query, "languageCode": "en"}
    if near:     # the places near it first (a bias: Autocomplete takes a bias or a restriction, not both); the box is checked below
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
    headers = _google_headers("location")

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
        except Exception as error:      # one place without its location is left out; all of them is a failure
            return error

    with ThreadPoolExecutor(max_workers=len(predictions[:LIMIT])) as pool:
        answers = list(pool.map(attempt, predictions[:LIMIT]))
    errors = [a for a in answers if isinstance(a, Exception)]
    if errors and len(errors) == len(answers):
        raise errors[0]
    return [a for a in answers if a and not isinstance(a, Exception)]


def near_point(lat: float, lon: float) -> tuple[float, float]:
    """The point to rank places near, to about 100 m: close enough to rank by, and nearby searches share the cache."""
    return round(lat, 3), round(lon, 3)


def _failed(service: str, error: Exception) -> None:
    status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
    log_event("place_search_failed", "A place search service failed", severity="WARNING", service=service,
              error_type=type(error).__name__, status_code=status)


@lru_cache(maxsize=256)      # a failed search raises, so it is not cached
def search(region_ids: tuple[str, ...], query: str, near: tuple[float, float] | None = None) -> tuple[str, tuple]:
    """Places inside any of the regions, those near `near` (lat, lon) first when given: (the service that answered,
    "google" or "tomtom", up to LIMIT places without repeats)."""
    boxes = tuple(area(region_id) for region_id in region_ids)
    found, source = None, "google"
    if os.getenv("GOOGLE_PLACES", "on") != "off":
        try:
            found = _google(query, boxes, near)
        except Exception as error:      # credentials, network, HTTP status (quota, API not enabled) or an unexpected body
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


# ---- A tapped point's name --------------------------------------------------------------------------------------------

class _NoAnswer(Exception):
    """Neither service answered (both failed or are off): not cached, so the next tap asks again."""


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
    answered = False
    if os.getenv("GOOGLE_PLACES", "on") != "off":
        try:
            found = _google_name(lat, lon)
            answered = True
            if found:
                return found
        except Exception as error:      # credentials, network, HTTP status (quota, API not enabled) or an unexpected body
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
    """{name, detail} of the place at a point tapped on the map (to about 10 m, so taps close together share the cache), or
    None: nothing named near it, or no service answered."""
    try:
        return _named(round(lat, 4), round(lon, 4))
    except _NoAnswer:
        return None
