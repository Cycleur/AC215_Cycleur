"""Street-level photos from Mapillary (crowd-sourced, CC-BY-SA 4.0) for the best-fitting places along a route.
Most places have none, since photos cluster on main roads, so the app asks for more places than it shows.
MAPILLARY_TOKEN stays on the server. Answers are cached for an hour because Mapillary's photo URLs expire."""
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

GRAPH = "https://graph.mapillary.com"
URL = f"{GRAPH}/images"
FIELDS = "id,computed_geometry,captured_at,compass_angle,is_pano,thumb_256_url,thumb_1024_url,thumb_2048_url"
DETAIL_FIELDS = "id,computed_geometry,captured_at,compass_angle,is_pano,thumb_256_url,thumb_1024_url,thumb_2048_url,creator"
IMAGE_ID = re.compile(r"[0-9]{1,20}")     # Mapillary image ids are numbers; nothing else goes into an address
TIMEOUT_S = 6
RADIUS_M = 40.0                 # a photo farther than this from the place does not show it
AGE_PENALTY_M = 8.0             # a photo counts as this many metres farther away for each year it is old
PANO_BONUS_M = 20.0             # a 360-degree panorama counts as this many metres nearer, since the rider can turn in it
# With a facing from sights.py, a panorama counts PANO_FACING_M nearer and a flat photo up to FACING_BONUS_M nearer, the
# more squarely it faces that way. FACING_BONUS_M <= PANO_FACING_M - PANO_BONUS_M, so a facing never loses a panorama.
PANO_FACING_M = 40.0
FACING_BONUS_M = 20.0
CACHE_S = 3600
CACHE_MAX = 2000
METRES_PER_DEGREE = 111320.0
WORKERS = 6
USER_AGENT = "Cycleur-course-project"

_cache: dict[tuple, tuple[float, dict | None]] = {}
_sequence_of: dict[str, tuple[float, str]] = {}           # image id -> its sequence id
_sequences: dict[str, tuple[float, list[str]]] = {}       # sequence id -> its image ids, in the order they were taken
_details: dict[str, tuple[float, dict | None]] = {}       # image id -> the photo, or None if it has nothing to show
_lock = threading.Lock()


class PhotosUnavailable(RuntimeError):
    """No token, or Mapillary did not answer."""


class PhotoNotFound(LookupError):
    """Mapillary does not know the photo, or it has no sequence or picture to show."""


def token() -> str:
    return os.getenv("MAPILLARY_TOKEN", "").strip()


def _box(lat: float, lon: float) -> tuple[float, float, float, float]:
    dlat = RADIUS_M / METRES_PER_DEGREE
    dlon = RADIUS_M / (METRES_PER_DEGREE * max(0.01, math.cos(math.radians(lat))))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def _pano(image: dict) -> str | None:
    """Picture of a 360-degree panorama, 2048 px wide if available, else 1024; None for a flat photo."""
    return (image.get("thumb_2048_url") or image.get("thumb_1024_url")) if image.get("is_pano") else None


def _compass(image: dict) -> float | None:
    angle = image.get("compass_angle")
    try:
        return float(angle) % 360 if angle is not None else None
    except (TypeError, ValueError):
        return None


def pick(images: list[dict], lat: float, lon: float, now: float | None = None, facing: float | None = None) -> dict | None:
    """The photo that shows the place best, or None. Nearer and newer photos win, and panoramas and flat photos that look
    toward `facing`, in degrees from north, count as nearer.
    Returns {id, thumb, large, captured_at, distance_m, link, is_pano, pano, compass}, with captured_at in ms."""
    now = time.time() if now is None else now
    best, best_cost = None, None
    kx = METRES_PER_DEGREE * math.cos(math.radians(lat))
    for image in images:
        point = (image.get("computed_geometry") or {}).get("coordinates")
        if not point or not image.get("thumb_256_url"):
            continue
        distance = ((point[0] - lon) * kx) ** 2 + ((point[1] - lat) * METRES_PER_DEGREE) ** 2
        distance **= 0.5
        if distance > RADIUS_M:
            continue
        taken = image.get("captured_at")
        years = max(0.0, (now - taken / 1000) / (365.25 * 86400)) if taken else 10.0
        cost = distance + AGE_PENALTY_M * years - _bonus(image, facing)
        if best_cost is None or cost < best_cost:
            best, best_cost, best_distance = image, cost, distance
    if best is None:
        return None
    return {"id": str(best["id"]), "thumb": best["thumb_256_url"], "large": best.get("thumb_1024_url") or best["thumb_256_url"],
            "captured_at": best.get("captured_at"), "distance_m": round(best_distance, 1),
            "link": f"https://www.mapillary.com/app/?pKey={best['id']}",
            "is_pano": bool(best.get("is_pano")), "pano": _pano(best), "compass": _compass(best)}


def _bonus(image: dict, facing: float | None) -> float:
    """Metres a photo counts as nearer: any panorama, or a flat photo that looks toward `facing`."""
    if _pano(image):
        return PANO_BONUS_M if facing is None else PANO_FACING_M
    compass = _compass(image)
    if facing is None or compass is None:
        return 0.0
    return FACING_BONUS_M * max(0.0, math.cos(math.radians(compass - facing)))


def _fetch(lat: float, lon: float) -> list[dict]:
    west, south, east, north = _box(lat, lon)
    try:
        answer = httpx.get(URL, params={"fields": FIELDS, "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}", "limit": 50},
                           headers={"Authorization": f"OAuth {token()}", "User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
        answer.raise_for_status()
        return answer.json().get("data", [])
    except (httpx.HTTPError, ValueError) as exc:
        raise PhotosUnavailable("Street photos could not be loaded.") from exc


def find(lat: float, lon: float, facing: float | None = None) -> dict | None:
    """Best photo of a place, or None. `facing` is the direction to its sight, see pick().
    Raises PhotosUnavailable when Mapillary cannot be reached."""
    # Round to about 11 m and 15 degrees so places that close share an answer.
    key = (round(lat, 4), round(lon, 4), None if facing is None else round(facing / 15) % 24)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    photo = pick(_fetch(lat, lon), lat, lon, facing=facing)
    with _lock:
        if len(_cache) >= CACHE_MAX:
            _cache.clear()
        _cache[key] = (time.time(), photo)
    return photo


def find_all(places: list[tuple]) -> list[dict | None]:
    """find() for each place in parallel, in order. A failed place gets None; if every place fails, PhotosUnavailable is
    raised so the app can tell "no photos here" from "the service is down"."""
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


def _recall(cache: dict, key: str) -> tuple | None:
    """(when, answer) if the cache holds a fresh answer for key."""
    with _lock:
        hit = cache.get(key)
    return hit if hit and time.time() - hit[0] < CACHE_S else None


def _remember(cache: dict, key: str, answer) -> None:
    with _lock:
        if len(cache) >= CACHE_MAX:
            cache.clear()
        cache[key] = (time.time(), answer)


def _unknown(answer: httpx.Response) -> bool:
    """Mapillary answers an id it does not know with 400 and error code 100 ("does not exist"), as Facebook's Graph API does."""
    if answer.status_code == 404:
        return True
    if answer.status_code != 400:
        return False
    try:
        error = answer.json().get("error")
    except (ValueError, AttributeError):
        return False
    return isinstance(error, dict) and error.get("code") == 100


def _get(path: str, **params) -> dict:
    """One Graph API answer. PhotoNotFound for an id Mapillary does not know, PhotosUnavailable when it fails."""
    try:
        answer = httpx.get(f"{GRAPH}/{path}", params=params,
                           headers={"Authorization": f"OAuth {token()}", "User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
        if _unknown(answer):
            raise PhotoNotFound("There is no such street photo.")
        answer.raise_for_status()
        body = answer.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PhotosUnavailable("Street photos could not be loaded.") from exc
    if not isinstance(body, dict):
        raise PhotosUnavailable("Street photos could not be loaded.")
    return body


def _sequence_ids(image_id: str) -> tuple[str, list[str]]:
    """The sequence a photo belongs to and the ids of all its photos, in the order they were taken."""
    hit = _recall(_sequence_of, image_id)
    if hit:
        sequence_id = hit[1]
    else:
        sequence_id = _get(image_id, fields="sequence").get("sequence")
        if not sequence_id or not isinstance(sequence_id, str):
            raise PhotoNotFound("The street photo is not part of a sequence.")
        _remember(_sequence_of, image_id, sequence_id)
    hit = _recall(_sequences, sequence_id)
    if hit:
        return sequence_id, hit[1]
    data = _get("image_ids", sequence_id=sequence_id).get("data")
    if not isinstance(data, list):
        raise PhotosUnavailable("Street photos could not be loaded.")
    ids = [str(item.get("id", "")) if isinstance(item, dict) else "" for item in data]     # "" keeps other ids in position
    _remember(_sequences, sequence_id, ids)
    return sequence_id, ids


def _shape(image_id: str, image: dict) -> dict | None:
    """A photo as the app gets it, or None when it has no place or picture to show."""
    try:
        point = (image.get("computed_geometry") or {}).get("coordinates")
        if not point or len(point) < 2 or not image.get("thumb_256_url"):
            return None
        compass, taken = image.get("compass_angle"), image.get("captured_at")
        return {"id": image_id, "lat": float(point[1]), "lon": float(point[0]),
                "compass": float(compass) if compass is not None else None,
                "captured_at": int(taken) if taken is not None else None, "is_pano": bool(image.get("is_pano")),
                "thumb": image["thumb_256_url"], "large": image.get("thumb_1024_url") or image["thumb_256_url"],
                "pano": _pano(image),
                "creator": (image.get("creator") or {}).get("username"),
                "link": f"https://www.mapillary.com/app/?pKey={image_id}"}
    except (AttributeError, TypeError, ValueError):
        return None


def _detail(image_id: str) -> dict | None:
    """One photo of a sequence (cached), None when it has no place or picture to show."""
    hit = _recall(_details, image_id)
    if hit:
        return hit[1]
    photo = _shape(image_id, _get(image_id, fields=DETAIL_FIELDS))
    _remember(_details, image_id, photo)
    return photo


def sequence(image_id: str, around: int = 12) -> dict:
    """Photos taken just before and after image_id in its Mapillary sequence, up to `around` on each side, in order.
    Neighbours that cannot be shown are left out, so each photo's "at" is its position in the whole sequence. "start" is
    the first photo's position and "index" is image_id's place in "images". Raises PhotoNotFound or PhotosUnavailable."""
    if not token():
        raise PhotosUnavailable("Street photos are not set up on this server.")
    if not IMAGE_ID.fullmatch(image_id):
        raise PhotoNotFound("There is no such street photo.")
    sequence_id, ids = _sequence_ids(image_id)
    if image_id not in ids:
        raise PhotosUnavailable("Street photos could not be loaded.")        # Mapillary contradicts itself
    here = ids.index(image_id)
    around = max(0, around)
    first = max(0, here - around)
    window = ids[first:here + around + 1]

    def one(neighbour):
        try:
            return _detail(neighbour) if IMAGE_ID.fullmatch(neighbour) else None
        except (PhotosUnavailable, PhotoNotFound) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        found = list(pool.map(one, window))
    asked = found[here - first]
    if isinstance(asked, Exception):
        raise asked
    if asked is None:
        raise PhotoNotFound("The street photo has no place or picture to show.")
    images = [dict(photo, at=first + k) for k, photo in enumerate(found) if isinstance(photo, dict)]
    return {"sequence_id": sequence_id, "total": len(ids), "start": images[0]["at"],
            "index": next(k for k, photo in enumerate(images) if photo["at"] == here), "images": images}
