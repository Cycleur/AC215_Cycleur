"""Climb along the chosen route, from bare-earth terrain (no buildings or trees), public domain, no key.

Heights come from the Terrain Tiles on AWS: elevation as PNG tiles, which in the US are the USGS 3D Elevation Program
(10 m, 3 m where flown). A few tiles per route, read in about 0.3 s. If they cannot be read, the USGS service itself is
asked, as before: the same data, but slow and sometimes down (measured 2026-11-27: answers took 5 to 17 s, 1 in 4 was a
502 or 504; 2026-12-13: 3 to 12 s, 2 failures in about 20).

Measured against the USGS service on 2026-12-13 (Boston, Seattle, Pittsburgh, Denver, New Orleans, a 26 km ride): the
heights differ by about 1 m on average, the total climb by 0 to 4 m, the steepest climb by less than 1 point.

Why not Open-Meteo's elevation: its 90 m surface model includes buildings and trees, which invents climbs in a city
(measured 2026-11-27: the flat Back Bay jumped between 5 and 15 m, and Beacon Hill came out as two steps)."""
import io
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache

import httpx
import numpy as np
from google.genai import types
from PIL import Image

from api.advisor.context import note
from api.advisor.tools import Tool, ToolContext, ToolResult, ride
from api.logging import log_event

TILES = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
ZOOM = 14              # a pixel is about 7 m at 42° N, as fine as the 10 m data under it; a 26 km ride reads 20 tiles
TILE_PX = 256
TILE_TIMEOUT_S = 4     # a tile comes back in 0.1 to 0.5 s
TILES_BUDGET_S = 5     # all tiles of a route; the rest of the tool's 20 s is left for the USGS service
URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/getSamples"
RISE_M = 1.5       # ignore smaller ups and downs: noise, kerbs, bridge joints
GRADE_M = 100      # a steepness only counts over at least this length
HTTP_TIMEOUT_S = 14
QUICK_FAILURE_S = 3   # a server error this fast is worth one more try; a slow one leaves no time for it


def _metres(a, b) -> float:
    x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot(x, math.radians(b[1] - a[1])) * 6371000


@lru_cache(maxsize=128)     # 256 KB each; nearby routes share tiles. A failed request is not cached
def _tile(x: int, y: int) -> np.ndarray:
    response = httpx.get(TILES.format(z=ZOOM, x=x, y=y), timeout=TILE_TIMEOUT_S)
    response.raise_for_status()
    rgb = np.asarray(Image.open(io.BytesIO(response.content)).convert("RGB"), dtype=np.float32)
    return rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768     # the Terrarium encoding, in metres


def from_tiles(points: tuple[tuple[float, float], ...]) -> list[float]:
    """Height at each point, interpolated between the four nearest pixels (across tile edges)."""
    scale = 2 ** ZOOM * TILE_PX
    pixels = [((lon + 180) / 360 * scale - 0.5,
               (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * scale - 0.5) for lon, lat in points]
    needed = sorted({((math.floor(x) + dx) // TILE_PX, (math.floor(y) + dy) // TILE_PX)
                     for x, y in pixels for dx in (0, 1) for dy in (0, 1)})
    pool = ThreadPoolExecutor(16)
    try:
        futures = {t: pool.submit(_tile, *t) for t in needed}
        if pending := wait(futures.values(), timeout=TILES_BUDGET_S).not_done:
            raise TimeoutError(f"{len(pending)} of {len(needed)} terrain tiles still loading")
        tiles = {t: f.result() for t, f in futures.items()}     # raises the first failure
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    def at(px: int, py: int) -> float:
        return float(tiles[(px // TILE_PX, py // TILE_PX)][py % TILE_PX, px % TILE_PX])

    heights = []
    for x, y in pixels:
        x0, y0 = math.floor(x), math.floor(y)
        fx, fy = x - x0, y - y0
        h = (at(x0, y0) * (1 - fx) * (1 - fy) + at(x0 + 1, y0) * fx * (1 - fy)
             + at(x0, y0 + 1) * (1 - fx) * fy + at(x0 + 1, y0 + 1) * fx * fy)
        # Below sea level is the sea floor of a bay or harbour under a bridge (the Golden Gate came out at -108 m),
        # never the road: count it as the water's surface. Dry land below the sea (New Orleans, -2 m) loses nothing
        # that matters for a climb.
        heights.append(max(h, 0.0))
    return heights


@lru_cache(maxsize=32)      # follow-up questions are about the same route; a failed request is not cached
def fetch(points: tuple[tuple[float, float], ...]) -> tuple[list[float | None], str]:
    """Heights along the route and where they came from: "tiles", or "usgs" when the tiles could not be read."""
    try:
        return from_tiles(points), "tiles"
    except Exception as error:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        log_event("advisor_tool_fallback", "Terrain tiles unavailable; asking the USGS service", severity="WARNING",
                  tool="get_elevation", error_type=type(error).__name__, status_code=status)
        return usgs(points), "usgs"


def usgs(points: tuple[tuple[float, float], ...]) -> list[float | None]:
    geometry = {"points": [[round(lon, 6), round(lat, 6)] for lon, lat in points], "spatialReference": {"wkid": 4326}}
    data = {"geometry": json.dumps(geometry), "geometryType": "esriGeometryMultipoint", "returnFirstValueOnly": "true",
            "f": "json"}
    start = time.monotonic()
    response = httpx.post(URL, timeout=HTTP_TIMEOUT_S, data=data)
    if response.status_code >= 500 and time.monotonic() - start < QUICK_FAILURE_S:
        response = httpx.post(URL, timeout=HTTP_TIMEOUT_S - QUICK_FAILURE_S, data=data)
    response.raise_for_status()
    found = {s["locationId"]: s["value"] for s in response.json()["samples"]}
    return [None if found.get(i) in (None, "NoData") else float(found[i]) for i in range(len(points))]


def analyse(points: list[tuple[float, float]], heights: list[float]) -> dict:
    """Total climb and descent and the steepest climb, after removing single-point spikes."""
    along = [0.0]
    for a, b in zip(points, points[1:]):
        along.append(along[-1] + _metres(a, b))
    smooth = [heights[0]] + [sorted(heights[i - 1:i + 2])[1] for i in range(1, len(heights) - 1)] + [heights[-1]]
    up = down = 0.0
    anchor = smooth[0]
    for h in smooth[1:]:
        if h - anchor >= RISE_M:
            up, anchor = up + h - anchor, h
        elif anchor - h >= RISE_M:
            down, anchor = down + anchor - h, h
    steepest, where, j = 0.0, 0.0, 0
    for i in range(len(smooth)):
        while j < len(smooth) - 1 and along[j] - along[i] < GRADE_M:
            j += 1
        run = along[j] - along[i]
        if run >= GRADE_M and (grade := (smooth[j] - smooth[i]) / run) > steepest:
            steepest, where = grade, along[i]
    return {"climb_m": up, "descent_m": down, "steepest_pct": steepest * 100, "steepest_at_km": where / 1000,
            "highest_m": max(smooth), "lowest_m": min(smooth), "length_km": along[-1] / 1000}


# Plain words for the figures, so that answers can say "almost flat, with one short steep bit near the end" and keep the
# numbers for hover. Each list is (upper bound, word); the first bound above the value wins.
HILLINESS = [(5, "almost flat"), (10, "gently rolling"), (20, "hilly"), (math.inf, "very hilly")]       # climb, m per km
STEEPNESS = [(3, None), (6, "a gentle climb"), (9, "a short steep bit"), (math.inf, "a steep climb")]   # steepest, %


def in_words(result: dict) -> dict:
    per_km = result["climb_m"] / max(result["length_km"], 0.5)
    words = {"Overall": next(w for bound, w in HILLINESS if per_km < bound)}
    if steepest := next(w for bound, w in STEEPNESS if result["steepest_pct"] < bound):
        share = result["steepest_at_km"] / max(result["length_km"], 0.1)
        where = ("right at the start" if share < 0.1 else "early on" if share < 0.35 else "around the middle"
                 if share < 0.65 else "later on" if share < 0.9 else "near the end")
        words["Steepest"] = f"{steepest} {where}"
    return words


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    points = ctx.request.route.selected_geometry
    try:
        heights, origin = fetch(tuple(points))
        known = [(p, h) for p, h in zip(points, heights) if h is not None]
        if len(known) < 0.8 * len(points) or len(known) < 3:
            return ToolResult.failed("no_data", "No elevation data for this route", "No elevation data for this route.")
        result = analyse([p for p, _ in known], [h for _, h in known])
    except Exception as error:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        log_event("advisor_tool_failed", "Advisor tool failed", severity="WARNING", tool="get_elevation",
                  error_type=type(error).__name__, status_code=status)
        return ToolResult.failed("elevation_unavailable", "Elevation data is unavailable",
                                 "The elevation service did not answer.")
    facts = [["Total climb", f"{round(result['climb_m'])} m"], ["Total descent", f"{round(result['descent_m'])} m"]]
    if result["steepest_pct"] >= 1:
        facts.append(["Steepest climb", f"{result['steepest_pct']:.0f}% about {result['steepest_at_km']:.1f} km after the start"])
    else:
        facts.append(["Steepest climb", "none to speak of"])
    summary = f"Climbs {facts[0][1]} and descends {facts[1][1]} in total; steepest climb: {facts[2][1]}."
    # The model gets the figures already worded, so that it says them in words; the page lists them as they are
    words = in_words(result)
    worded = {"Overall": note(words["Overall"], f"{facts[0][1]} of climb and {facts[1][1]} of descent in total")}
    worded["Steepest"] = note(words["Steepest"], facts[2][1]) if "Steepest" in words else "no climbs to speak of"
    return ToolResult(data={"elevation": worded, "note": "Estimates from a terrain model; bridges and ramps may be off."},
                      words={"Overall": words["Overall"], "Steepest": words.get("Steepest", "no climbs to speak of")},
                      said=f"The route is {words['Overall']}, with {words.get('Steepest', 'no climbs to speak of')}.",
                      summary=summary, scores=facts, sources=[SOURCES[origin]])


SOURCES = {
    "tiles": ride.source("terrain-tiles", "Elevation from the Terrain Tiles on AWS (in the US, the USGS 3D Elevation Program)",
                         "https://registry.opendata.aws/terrain-tiles/"),
    "usgs": ride.source("usgs-3dep", "Elevation from the USGS 3D Elevation Program", "https://www.usgs.gov/3d-elevation-program"),
}


tool = Tool(
    declaration=types.FunctionDeclaration(
        name="get_elevation",
        description="Total climb, descent and the steepest climb of the chosen route. Call it for anything about hills, "
                    "steepness, effort, whether the route suits a beginner, what to wear or bring, or whether to set off.",
        parameters={"type": "object", "properties": {}}),
    run=_run, key="elevation", starting="Checking the climb along your route…", timeout_s=20, topic="elevation")
