"""What the weather and sunset tools share: where the ride is and when it happens. All of it comes from the request."""
import re
from datetime import datetime, timedelta

from api.advisor.context import local_time
from api.advisor.tools import ToolContext

SPEED_KMH = 15              # assumed riding speed; the app has no better estimate of how long the ride takes
MAX_START_MIN = 2880        # two days ahead

START_ARGUMENT = {"type": "integer", "minimum": 0, "maximum": MAX_START_MIN,
                  "description": "Minutes from now until the rider sets off (0 = now). 'In two hours' is 120."}
START_AT_ARGUMENT = {"type": "string",
                     "description": "The clock time the rider sets off, when they name one, as 24-hour HH:MM in their local "
                                    "time: 'at 4:30 pm' is '16:30'. Give this instead of working out start_in_minutes."}
START_PROPERTIES = {"start_in_minutes": START_ARGUMENT, "start_at": START_AT_ARGUMENT}
CLOCK = re.compile(r"\s*(\d{1,2})(?:[:.h](\d{2}))?\s*([ap])?\.?\s*m?\.?\s*", re.I)
JUST_GONE_MIN = 30          # a clock time this far in the past means "now", not the same time tomorrow


def speed(ctx: ToolContext) -> float:
    """The rider's usual speed when they asked to have it remembered, else the assumed one."""
    return next((m.speed_kmh for m in ctx.request.memories if m.kind == "speed" and m.speed_kmh), SPEED_KMH)


def wait_minutes(args: dict, now: datetime) -> int:
    """Minutes from `now` until the rider sets off: from start_at (a clock time, worked out here so the model never has to
    do the sum) or else start_in_minutes. A clock time already past is tomorrow's, unless it has only just gone."""
    if (clock := CLOCK.fullmatch(str(args.get("start_at") or ""))) and clock[1]:
        hour, minute, half = int(clock[1]), int(clock[2] or 0), (clock[3] or "").lower()
        if half and 1 <= hour <= 12:
            hour = hour % 12 + (12 if half == "p" else 0)
        if hour < 24 and minute < 60:
            start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if start < now - timedelta(minutes=JUST_GONE_MIN):
                start += timedelta(days=1)
            return min(max(round((start - now).total_seconds() / 60), 0), MAX_START_MIN)
    try:
        wait = int(args.get("start_in_minutes") or 0)
    except (TypeError, ValueError):
        wait = 0
    return min(max(wait, 0), MAX_START_MIN)


def window(args: dict, ctx: ToolContext) -> tuple[datetime, datetime]:
    """Start and end of the ride in the route's local time."""
    now = local_time(ctx.request)
    start = now + timedelta(minutes=wait_minutes(args, now))
    minutes = ctx.request.route.selected_summary.distance_m / 1000 / speed(ctx) * 60
    return start, start + timedelta(minutes=round(minutes))


def middle(ctx: ToolContext) -> tuple[float, float]:
    """(lat, lon) halfway along the chosen route."""
    points = ctx.request.route.selected_geometry
    lon, lat = points[len(points) // 2]
    return lat, lon


def source(key: str, title: str, url: str) -> dict:
    """A data credit, in the shape of a knowledge source so the page lists it the same way."""
    return {"chunk_id": key, "text": "", "distance": None, "metadata": {"title": title, "source_url": url, "source_id": key}}
