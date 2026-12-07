"""Street-level photos for the places along a route (Mapillary, crowd-sourced, CC-BY-SA 4.0).

route_search.spots() says where along a route the roads fit the rider best; here the photo nearest to each of those places is
looked up, so the app can show what is there. Most places have none (the photos are concentrated on main roads), so the
app asks for more places than it shows. The token (MAPILLARY_TOKEN) stays on the server. Answers are cached for an hour: the
photo addresses Mapillary returns stop working after a while."""
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

URL = "https://graph.mapillary.com/images"
FIELDS = "id,computed_geometry,captured_at,is_pano,thumb_256_url,thumb_1024_url"
TIMEOUT_S = 6
RADIUS_M = 40.0                 # a photo farther than this from the place does not show it
AGE_PENALTY_M = 8.0             # a photo counts as this many metres farther away for each year it is old
CACHE_S = 3600
CACHE_MAX = 2000
METRES_PER_DEGREE = 111320.0
WORKERS = 6
USER_AGENT = "Cycleur-course-project"

_cache: dict[tuple[float, float], tuple[float, dict | None]] = {}
_lock = threading.Lock()


class PhotosUnavailable(RuntimeError):
    """No token, or Mapillary did not answer."""


def token() -> str:
    return os.getenv("MAPILLARY_TOKEN", "").strip()


def _box(lat: float, lon: float) -> tuple[float, float, float, float]:
    dlat = RADIUS_M / METRES_PER_DEGREE
    dlon = RADIUS_M / (METRES_PER_DEGREE * max(0.01, math.cos(math.radians(lat))))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def pick(images: list[dict], lat: float, lon: float, now: float | None = None) -> dict | None:
    """The photo that shows the place best: near it, not a 360-degree panorama (it looks bent as a thumbnail), and newer
    when two are about as near. {id, thumb, large, captured_at (ms), distance_m, link} or None."""
    now = time.time() if now is None else now
    best, best_cost = None, None
    kx = METRES_PER_DEGREE * math.cos(math.radians(lat))
    for image in images:
        point = (image.get("computed_geometry") or {}).get("coordinates")
        if not point or image.get("is_pano") or not image.get("thumb_256_url"):
            continue
        distance = ((point[0] - lon) * kx) ** 2 + ((point[1] - lat) * METRES_PER_DEGREE) ** 2
        distance **= 0.5
        if distance > RADIUS_M:
            continue
        taken = image.get("captured_at")
        years = max(0.0, (now - taken / 1000) / (365.25 * 86400)) if taken else 10.0
        cost = distance + AGE_PENALTY_M * years
        if best_cost is None or cost < best_cost:
            best, best_cost, best_distance = image, cost, distance
    if best is None:
        return None
    return {"id": str(best["id"]), "thumb": best["thumb_256_url"], "large": best.get("thumb_1024_url") or best["thumb_256_url"],
            "captured_at": best.get("captured_at"), "distance_m": round(best_distance, 1),
            "link": f"https://www.mapillary.com/app/?pKey={best['id']}"}


def _fetch(lat: float, lon: float) -> list[dict]:
    west, south, east, north = _box(lat, lon)
    try:
        answer = httpx.get(URL, params={"fields": FIELDS, "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}", "limit": 50},
                           headers={"Authorization": f"OAuth {token()}", "User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
        answer.raise_for_status()
        return answer.json().get("data", [])
    except (httpx.HTTPError, ValueError) as exc:
        raise PhotosUnavailable("Street photos could not be loaded.") from exc


def find(lat: float, lon: float) -> dict | None:
    """The best photo of a place, or None where there is none. PhotosUnavailable when Mapillary cannot be asked."""
    key = (round(lat, 4), round(lon, 4))            # about 11 m: places that close share an answer
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    photo = pick(_fetch(lat, lon), lat, lon)
    with _lock:
        if len(_cache) >= CACHE_MAX:
            _cache.clear()
        _cache[key] = (time.time(), photo)
    return photo


def find_all(places: list[tuple[float, float]]) -> list[dict | None]:
    """find() for each place, in order, several at once. A place Mapillary fails on gets None; all failing raises
    PhotosUnavailable (so the app can tell "no photos here" from "the service is down")."""
    if not token():
        raise PhotosUnavailable("Street photos are not set up on this server.")
    failed = []

    def one(place):
        try:
            return find(*place)
        except PhotosUnavailable as exc:
            failed.append(exc)
            return None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        photos = list(pool.map(one, places))
    if places and len(failed) == len(places):
        raise failed[0]
    return photos
