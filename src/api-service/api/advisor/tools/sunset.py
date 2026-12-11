"""Sunrise, sunset and daylight for the day of the ride.

Sunsethue comes first when SUNSETHUE_API_KEY is set (tools/sunsethue.py): it also forecasts how good the sunset will look.
The standard sunrise equation, computed here, is the fallback (no key, quota used up, service down) and always gives
"Dark by", which Sunsethue does not return."""
import math
from datetime import date, datetime, timezone, tzinfo

from google.genai import types

from api.advisor.tools import Tool, ToolContext, ToolResult, ride, sunsethue
from api.logging import log_event

J2000 = 2451545.0
SUNSET = -0.833      # sun's height in degrees: upper edge on the horizon, with refraction
NEAR_MIN = 120       # say how long before the golden hour a ride ends only when it is this close
CIVIL_DUSK = -6.0    # end of usable daylight
GOLDEN = 6.0         # evening golden hour begins


def sun_time(day: date, lat: float, lon: float, height: float, zone: tzinfo, rising: bool = False) -> datetime | None:
    """When the sun is `height` degrees above the horizon (evening, or morning if `rising`). None if it never is."""
    n = day.toordinal() + 1721425 - J2000      # days from 2000-01-01 noon to noon of `day` (1721425 + ordinal = Julian day)
    mean_noon = n - lon / 360
    anomaly = math.radians((357.5291 + 0.98560028 * mean_noon) % 360)
    centre = 1.9148 * math.sin(anomaly) + 0.02 * math.sin(2 * anomaly) + 0.0003 * math.sin(3 * anomaly)
    ecliptic = math.radians((math.degrees(anomaly) + centre + 180 + 102.9372) % 360)
    transit = J2000 + mean_noon + 0.0053 * math.sin(anomaly) - 0.0069 * math.sin(2 * ecliptic)
    declination = math.asin(math.sin(ecliptic) * math.sin(math.radians(23.4397)))
    phi = math.radians(lat)
    cos_hour = (math.sin(math.radians(height)) - math.sin(phi) * math.sin(declination)) / (math.cos(phi) * math.cos(declination))
    if not -1 <= cos_hour <= 1:
        return None
    julian = transit + (-1 if rising else 1) * math.degrees(math.acos(cos_hour)) / 360
    moment = datetime.fromtimestamp((julian - 2440587.5) * 86400, tz=timezone.utc).astimezone(zone)
    return moment.replace(second=0, microsecond=0)      # seconds dropped: errs towards less daylight


def _warn(error: Exception) -> None:
    status = getattr(getattr(error, "response", None), "status_code", None)
    log_event("advisor_tool_failed", "Advisor tool failed", severity="WARNING", tool="sunsethue",
              error_type=type(error).__name__, status_code=status)      # never the request: it carries the key


def _span(pair, zone) -> tuple[datetime, datetime] | None:
    if not pair or len(pair) != 2 or not all(pair):
        return None
    first, last = (sunsethue.moment(value, zone) for value in pair)
    return first, last


def _hours(span) -> str:
    return f"{span[0]:%H:%M} to {span[1]:%H:%M}"


def _during(start: datetime, end: datetime, first: datetime, last: datetime) -> str:
    """Whether the ride meets the golden hour. Said here because the model gets such comparisons wrong."""
    if end <= first:
        gap = round((first - end).total_seconds() / 60)
        return f"no, the ride ends {gap} min before it starts" if gap <= NEAR_MIN else "no"
    if start >= last:
        return "no, it is over before the ride starts"
    return f"yes, from {max(start, first):%H:%M} to {min(end, last):%H:%M}"


def _forecast(lat, lon, day, zone) -> dict:
    """The evening as Sunsethue sees it. Raises when it cannot be had."""
    data = sunsethue.event(lat, lon, day, "sunset", forecast=True)
    magics = data.get("magics") or {}
    found = {"sunset": sunsethue.moment(data["time"], zone), "golden": _span(magics.get("golden_hour"), zone),
             "blue": _span(magics.get("blue_hour"), zone), "quality": None, "cloud": None}
    if data.get("model_data") and data.get("quality") is not None:
        percent = f"{data['quality']:.0%}"
        label = str(data.get("quality_text") or "").lower()
        found["quality"] = f"{label} ({percent})" if label else percent
        if data.get("cloud_cover") is not None:
            found["cloud"] = f"{data['cloud_cover']:.0%}"
    return found


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    start, end = ride.window(args, ctx)
    lat, lon = ride.middle(ctx)
    sunrise = sun_time(start.date(), lat, lon, SUNSET, start.tzinfo, rising=True)
    sunset, dusk, golden = (sun_time(start.date(), lat, lon, h, start.tzinfo) for h in (SUNSET, CIVIL_DUSK, GOLDEN))
    online, sources, note = None, [], ""
    if sunsethue.api_key():
        try:
            online = _forecast(lat, lon, start.date(), start.tzinfo)
        except Exception as error:      # quota, key, network or an unexpected body: the local times still answer
            _warn(error)
            note = "Sunset forecast unavailable; times computed here."
        else:
            sunset = online["sunset"]
            sources = [ride.source("sunsethue", "Sunset forecast by Sunsethue", "https://sunsethue.com/")]
            try:
                sunrise = sunsethue.moment(sunsethue.event(lat, lon, start.date(), "sunrise", forecast=False)["time"],
                                           start.tzinfo)
            except Exception as error:
                _warn(error)
    if sunrise is None or sunset is None or dusk is None:
        return ToolResult.failed("no_sunset", "The sun does not rise or set that day", "No sunset time for that day.")
    minutes = lambda a, b: round((a - b).total_seconds() / 60)
    facts = [["Sunrise", f"{sunrise:%H:%M}"], ["Sunset", f"{sunset:%H:%M}"], ["Dark by", f"{dusk:%H:%M}"],
             ["Ride time", f"{start:%H:%M} to {end:%H:%M}"]]
    window = online["golden"] if online else None
    if window:
        facts.append(["Golden hour", _hours(window)])
    elif golden:
        facts.append(["Golden hour from", f"{golden:%H:%M}"])
        window = (golden, sunset)       # computed here only up to sunset
    if window:
        facts.append(["Ride during golden hour", _during(start, end, *window)])
    quality = online["quality"] if online else None
    if online:
        if online["blue"]:
            facts.append(["Blue hour", _hours(online["blue"])])
        facts.extend([label, online[key]] for label, key in
                     (("Sunset quality", "quality"), ("Cloud cover at sunset", "cloud")) if online[key])
    if start < sunrise:
        facts.append(["Ride starts before sunrise by", f"{minutes(sunrise, start)} min"])
        light = "the ride would start before sunrise"
    elif end > sunset:
        facts.append(["Ride ends after sunset by", f"{minutes(end, sunset)} min"])
        if end > dusk:          # how much of it is really in the dark, so that "after sunset" is not read as "mostly dark"
            facts.append(["Riding in the dark", "all of it" if start >= dusk else f"the last {minutes(end, dusk)} min"])
        light = f"the ride would end after sunset, at {end:%H:%M}"
    else:
        facts.append(["Sun sets after the ride ends by", f"{minutes(sunset, end)} min"])
        light = f"the ride would end in daylight, at {end:%H:%M}"
    # On the page: what a rider reads at a glance. Blue hour, cloud cover and the overlap line stay with the model.
    hidden = {"Blue hour", "Cloud cover at sunset", "Ride during golden hour"} | (set() if start < sunrise else {"Sunrise"})
    shown = [fact for fact in facts if fact[0] not in hidden]
    looks = f", expected to be {quality}" if quality else ""
    summary = f"Sunrise {sunrise:%H:%M}, sunset {sunset:%H:%M}{looks}; {light}."
    data = {"daylight": dict(facts), "assumed_speed_kmh": ride.speed(ctx)}
    if not quality:
        data["note"] = "No forecast of how the sunset will look: do not guess it."
    return ToolResult(data=data, summary=summary, scores=facts, shown=shown, sources=sources, note=note)


tool = Tool(
    declaration=types.FunctionDeclaration(
        name="get_sunset",
        description="Sunrise, sunset, darkness and golden-hour times for the day of the ride, whether it is ridden in daylight, "
                    "and how good the sunset is expected to look. Call it for anything about sunset, darkness, lights today, "
                    "views at dusk, whether the sunset is worth seeing, what to wear or bring, or whether to set off.",
        parameters={"type": "object", "properties": ride.START_PROPERTIES}),
    run=_run, key="sunset", starting="Checking today's sunset…", timeout_s=10, topic="sunset")     # two calls of up to 4 s
