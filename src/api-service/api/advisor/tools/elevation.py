"""Climb along the chosen route, from the USGS 3D Elevation Program (bare earth, public domain, no key, US only).

Why not Open-Meteo's elevation: its 90 m surface model includes buildings and trees, which invents climbs in a city
(measured 2026-11-27: the flat Back Bay jumped between 5 and 15 m, and Beacon Hill came out as two steps)."""
import json
import math
import time
from functools import lru_cache

import httpx
from google.genai import types

from api.advisor.tools import Tool, ToolContext, ToolResult, ride
from api.logging import log_event

URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/getSamples"
RISE_M = 1.5       # ignore smaller ups and downs: noise, kerbs, bridge joints
GRADE_M = 100      # a steepness only counts over at least this length
# The service is sometimes slow or briefly broken (measured 2026-11-27: answers took 5 to 17 s, 1 in 4 was a 502 or 504)
HTTP_TIMEOUT_S = 18
QUICK_FAILURE_S = 3   # a server error this fast is worth one more try; a slow one leaves no time for it


def _metres(a, b) -> float:
    x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot(x, math.radians(b[1] - a[1])) * 6371000


@lru_cache(maxsize=32)      # follow-up questions are about the same route; a failed request is not cached
def fetch(points: tuple[tuple[float, float], ...]) -> list[float | None]:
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
            "highest_m": max(smooth), "lowest_m": min(smooth)}


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    points = ctx.request.route.selected_geometry
    try:
        heights = fetch(tuple(points))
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
    return ToolResult(data={"elevation": dict(facts), "note": "Estimates from a terrain model; bridges and ramps may be off."},
                      summary=summary, scores=facts,
                      sources=[ride.source("usgs-3dep", "Elevation from the USGS 3D Elevation Program",
                                           "https://www.usgs.gov/3d-elevation-program")])


tool = Tool(
    declaration=types.FunctionDeclaration(
        name="get_elevation",
        description="Total climb, descent and the steepest climb of the chosen route. Call it for anything about hills, "
                    "steepness, effort, whether the route suits a beginner or whether to set off.",
        parameters={"type": "object", "properties": {}}),
    run=_run, key="elevation", starting="Checking the climb along your route…", timeout_s=20, topic="elevation")
