"""What the weather and sunset tools share: where the ride is and when it happens. All of it comes from the request."""
from datetime import datetime, timedelta

from api.advisor.context import local_time
from api.advisor.tools import ToolContext

SPEED_KMH = 15              # assumed riding speed; the app has no better estimate of how long the ride takes
MAX_START_MIN = 2880        # two days ahead

START_ARGUMENT = {"type": "integer", "minimum": 0, "maximum": MAX_START_MIN,
                  "description": "Minutes from now until the rider sets off (0 = now). 'In two hours' is 120."}


def speed(ctx: ToolContext) -> float:
    """The rider's usual speed when they asked to have it remembered, else the assumed one."""
    return next((m.speed_kmh for m in ctx.request.memories if m.kind == "speed" and m.speed_kmh), SPEED_KMH)


def window(args: dict, ctx: ToolContext) -> tuple[datetime, datetime]:
    """Start and end of the ride in the route's local time."""
    try:
        wait = int(args.get("start_in_minutes") or 0)
    except (TypeError, ValueError):
        wait = 0
    start = local_time(ctx.request) + timedelta(minutes=min(max(wait, 0), MAX_START_MIN))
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
