# What the road graph records about each street besides its shape, read from OpenStreetMap tags. A missing tag stays
# missing (None): "not mapped" is not the same as "no". Used by build_graph.py; pure functions, unit-tested.
import json
import math

# Surfaces that are not sealed: rough or slow on a road bike
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone", "woodchips", "compacted"}


def present(value):
    return value is not None and not (isinstance(value, float) and math.isnan(value)) and value != ""


def tags_of(value) -> dict:
    """The extra tags column of pyrosm: a JSON string, a dict or nothing."""
    if isinstance(value, dict):
        return value
    try:
        found = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def speed_mph(value) -> float | None:
    """Posted limit in mph. OSM writes "25 mph", or a bare number meaning km/h."""
    if not present(value):
        return None
    words = str(value).split(";")[0].strip().lower().split()
    try:
        number = float(words[0])
    except (ValueError, IndexError):
        return None
    return round(number if words[-1] == "mph" else number / 1.609344, 1)


def lit_flag(value) -> int | None:
    """1 lit, 0 mapped as unlit, None not mapped."""
    if not present(value):
        return None
    return 0 if str(value).lower() == "no" else 1


def bike_kind(highway, cycleway_values, bicycle) -> str | None:
    """"path": away from cars. "lane": a marked or separated lane on the road. "shared": only sharrows. None: nothing mapped."""
    if highway == "cycleway" or (highway in ("path", "footway", "pedestrian") and bicycle in ("yes", "designated")):
        return "path"
    values = {str(v) for v in cycleway_values if present(v)}
    if values & {"lane", "track", "opposite_lane", "opposite_track"}:
        return "lane"
    if values & {"shared_lane", "share_busway", "opposite_share_busway"}:
        return "shared"
    return None


def oneway_flag(oneway, junction, bicycle_exception, cycleway_values) -> int:
    """1: a bike may only ride from u to v. -1: only from v to u. 0: both ways (or bikes are exempt)."""
    if bicycle_exception == "no" or any(str(v).startswith("opposite") for v in cycleway_values if present(v)):
        return 0
    if str(oneway) == "-1":
        return -1
    if str(oneway) in ("yes", "true", "1") or (junction == "roundabout" and str(oneway) != "no"):
        return 1
    return 0


def edge_attributes(row: dict) -> dict:
    """The attribute columns of one segment, from a pyrosm edge row given as a dict."""
    extra = tags_of(row.get("tags"))
    cycleway = [row.get("cycleway")] + [extra.get(f"cycleway:{side}") for side in ("left", "right", "both")]
    surface = row.get("surface")
    return dict(way_id=int(row["id"]) if present(row.get("id")) else -1,
                maxspeed_mph=speed_mph(row.get("maxspeed")),
                lit=lit_flag(row.get("lit")),
                surface=str(surface) if present(surface) else None,
                bike=bike_kind(row.get("highway"), cycleway, row.get("bicycle")),
                oneway=oneway_flag(row.get("oneway"), row.get("junction"), row.get("oneway:bicycle"), cycleway))


def restriction(tags: dict, members: list[tuple[str, str, int]]) -> tuple[int, int, int, str] | None:
    """A turn restriction as (from way, via node, to way, "no" | "only") from a relation's tags and
    (type, role, id) members. None if it does not apply to bikes or is not a simple turn at one node."""
    rule = str(tags.get("restriction", ""))
    if tags.get("type") != "restriction" or not rule.startswith(("no_", "only_")) or "bicycle" in str(tags.get("except", "")):
        return None
    start = [i for kind, role, i in members if role == "from" and kind == "way"]
    via = [i for kind, role, i in members if role == "via" and kind == "node"]
    end = [i for kind, role, i in members if role == "to" and kind == "way"]
    if len(start) != 1 or len(via) != 1 or len(end) != 1:
        return None
    return start[0], via[0], end[0], rule.split("_")[0]
