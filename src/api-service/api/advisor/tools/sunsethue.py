"""Client for the Sunsethue API (https://sunsethue.com/dev-api): sunrise and sunset times plus a forecast of how good they
will look. Needs SUNSETHUE_API_KEY. The free plan has a daily quota (1000 credits, 5 per forecast event) and is not for
commercial use, so answers are cached until the next forecast run."""
import os
import time
from datetime import date, datetime, tzinfo

import httpx

URL = "https://api.sunsethue.com/event"
TIMEOUT_S = 4
CACHE_MIN_S, CACHE_MAX_S = 600, 6 * 3600     # forecasts are updated every 6 hours
CACHE_SIZE = 256

_cache: dict[tuple, tuple[float, dict]] = {}


def api_key() -> str:
    return os.getenv("SUNSETHUE_API_KEY", "").strip()


def moment(value: str, zone: tzinfo) -> datetime:
    """A UTC time from the API in the route's time zone, seconds dropped."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone).replace(second=0, microsecond=0)


def _expires(next_update: str | None) -> float:
    now = time.time()
    try:
        wait = datetime.fromisoformat(next_update.replace("Z", "+00:00")).timestamp() - now
    except (AttributeError, ValueError):
        wait = CACHE_MAX_S
    return now + min(max(wait, CACHE_MIN_S), CACHE_MAX_S)


def event(lat: float, lon: float, day: date, kind: str, forecast: bool) -> dict:
    """The `data` object of one "sunrise" or "sunset" on a local date. Raises on any failure."""
    key = (round(lat, 2), round(lon, 2), day.isoformat(), kind, forecast)     # about 1 km: less revealing, and cacheable
    cached = _cache.get(key)
    if cached and time.time() < cached[0]:
        return cached[1]
    response = httpx.get(URL, timeout=TIMEOUT_S, headers={"x-api-key": api_key()},   # a header: never in a URL or a log
                         params={"latitude": key[0], "longitude": key[1], "date": key[2], "type": kind,
                                 "forecast": "true" if forecast else "false"})
    response.raise_for_status()
    body = response.json()
    data = body["data"]
    if len(_cache) >= CACHE_SIZE:
        _cache.clear()
    _cache[key] = (_expires(body.get("next_expected_update")), data)
    return data
