# What the road graph records about each street besides its shape, and where bikes may not go, read from OpenStreetMap
# tags. A missing tag stays missing (None): "not mapped" is not the same as "no". Used by build_graph.py; pure functions,
# unit-tested.
import json
import math
from typing import NamedTuple

# Surfaces that are not sealed: rough or slow on a road bike
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone", "woodchips", "compacted"}
BIKES_MAY = {"yes", "designated", "permissive"}             # bicycle=... lets bikes in, whatever the other tags say
CLOSED = {"no", "private", "permit", "residents"}           # access=... of a gate that is not open to everyone
GATES = {"gate", "swing_gate", "lift_gate", "sliding_gate", "hampshire_gate", "chain"}
TOO_NARROW = {"turnstile", "full-height_turnstile", "kissing_gate", "stile"}        # no bike fits through
# A gate on one of these is not closed for good: it belongs to a drawbridge or an underpass
MAIN_ROADS = {f"{kind}{link}" for kind in ("trunk", "primary", "secondary", "tertiary") for link in ("", "_link")}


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


def oneway_flag(oneway, junction, bicycle_oneway, cycleway_values, lane_oneways=()) -> int:
    """1: a bike may only ride from u to v. -1: only from v to u. 0: both ways.
    bicycle_oneway is oneway:bicycle, which speaks for bikes alone. lane_oneways are the oneway tags of the bike lanes: a
    lane against the street, or one for both directions, opens the street to bikes."""
    if bicycle_oneway == "no" or any(str(v).startswith("opposite") for v in cycleway_values if present(v)):
        return 0
    says = str(bicycle_oneway) if str(bicycle_oneway) in ("yes", "true", "1", "-1") else str(oneway)
    direction = -1 if says == "-1" else int(says in ("yes", "true", "1") or (junction == "roundabout" and says != "no"))
    return 0 if {"no", "-1" if direction == 1 else "yes"} & {str(v) for v in lane_oneways} else direction


def bus_only(highway, bicycle) -> bool:
    """A road built for buses, unless bikes are let in too."""
    return highway in ("busway", "bus_guideway") and bicycle not in BIKES_MAY


def closed_gate(tags: dict) -> bool:
    """A gate that a rider cannot pass: marked as not open to everyone, locked, or too narrow for a bike."""
    barrier, bicycle = tags.get("barrier"), tags.get("bicycle")
    if barrier not in GATES | TOO_NARROW or bicycle in BIKES_MAY or bicycle == "dismount":
        return False
    return barrier in TOO_NARROW or bicycle in CLOSED or tags.get("access") in CLOSED or tags.get("locked") == "yes"


# The columns of pyrosm that edge_attributes reads; build_graph.py leaves the others behind
EDGE_COLUMNS = ("id", "tags", "highway", "bicycle", "cycleway", "surface", "maxspeed", "lit", "oneway", "oneway:bicycle", "junction")


def edge_attributes(row: dict) -> dict:
    """The attribute columns of one segment, from a pyrosm edge row given as a dict."""
    extra = tags_of(row.get("tags"))
    sides = ("left", "right", "both")
    cycleway = [row.get("cycleway")] + [extra.get(f"cycleway:{side}") for side in sides]
    lane_oneways = [extra.get(key) for key in ("cycleway:oneway", *(f"cycleway:{side}:oneway" for side in sides))]
    surface = row.get("surface")
    return dict(way_id=int(row["id"]) if present(row.get("id")) else -1,
                maxspeed_mph=speed_mph(row.get("maxspeed")),
                lit=lit_flag(row.get("lit")),
                surface=str(surface) if present(surface) else None,
                bike=bike_kind(row.get("highway"), cycleway, row.get("bicycle")),
                oneway=oneway_flag(row.get("oneway"), row.get("junction"), row.get("oneway:bicycle"), cycleway, lane_oneways),
                walk=int(row.get("bicycle") == "dismount"))


class Restriction(NamedTuple):
    """A turn restriction from one street to another."""
    from_way: int
    via: int | None            # the node where the streets meet; None with streets in between
    to_way: int
    kind: str                  # "no": not this way. "only": no other way
    via_ways: tuple = ()       # the streets in between, as on a divided road
    hours: str | None = None   # when it holds, as OSM writes it; None: always


def turn_restrictions(tags: dict, members: list[tuple[str, str, int]]) -> list[Restriction]:
    """The turn restrictions of a relation, from its tags and (type, role, id) members: none when it does not apply to
    bikes, forbids a turn only at a red light, or lacks a street."""
    rule = str(tags.get("restriction:bicycle") or tags.get("restriction") or tags.get("restriction:conditional") or "")
    rule, _, hours = rule.partition("@")                    # "no_left_turn @ (Mo-Fr 07:00-09:00)"
    rule = rule.replace(" ", "")
    if (tags.get("type") != "restriction" or not rule.startswith(("no_", "only_")) or "bicycle" in str(tags.get("except", ""))
            or rule.endswith("_on_red") or rule == "only_u_turn"):
        return []
    ids = lambda role, kind: [i for k, r, i in members if (r, k) == (role, kind)]
    nodes, ways = ids("via", "node"), ids("via", "way")
    if len(nodes) != (0 if ways else 1):
        return []
    return [Restriction(come, nodes[0] if nodes else None, leave, rule.split("_")[0], tuple(ways), hours.strip(" ()") or None)
            for come in ids("from", "way") for leave in ids("to", "way")]
