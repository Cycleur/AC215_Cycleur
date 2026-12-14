"""Route planning: request/response contract and the orchestration of preference parsing, prediction and search.

Three entry points share one implementation:
  plan()        shortest route and the cells that will be predicted (instant, needs no text)
  plan_route()  the full result in one response
  stream()      the same work as plan_route(), reported as events while it runs (newline-delimited JSON)
"""
import dataclasses
import json
import math
import queue
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from api import (loops, model_client, network, preference_parser, regions, ride_scores, road_graph, route_search, sampling,
                 scenery, score_cache, sights, yardstick)
from api.schemas import DIMENSION_NAMES, AgentResult, DimensionWeight, Preference, TileScore, Wish
from api.logging import record_fields

RouteKind = Literal["shortest", "efficient", "balanced", "preferred"]


class Coordinate(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


SAME_PLACE_M = 50.0       # a destination this close to the origin is the origin: the ride comes back


class RoutePlanRequest(BaseModel):
    """A ride from origin to destination, optionally through up to loops.MAX_VIA points in between (via). Without a destination
    the ride goes through the via points and back to the origin: a loop. With loop_m instead of both, a loop of about that length
    (metres) from the origin, in the directions that fit best (loops.py). A destination at the origin (SAME_PLACE_M) is the
    same as none when there are via points or loop_m."""
    origin: Coordinate
    destination: Coordinate | None = None
    via: list[Coordinate] = Field(default_factory=list, max_length=loops.MAX_VIA)
    loop_m: float | None = Field(default=None, ge=loops.MIN_LOOP_M, le=loops.MAX_LOOP_M)
    region_id: str = Field(max_length=100)   # the region the two points are in: no region is the default
    # precomputed: the region's scores computed in advance (instant); live: the Model Service scores the cells now
    score_source: Literal["precomputed", "live"] = "precomputed"
    # How much longer than the shortest route the options may be: a share of it and metres, the smaller one wins
    # (default route_search.MAX_DETOUR and MAX_EXTRA_M). Larger values search, and score, a larger area.
    max_detour: float | None = Field(default=None, gt=0, le=1)
    max_extra_m: float | None = Field(default=None, gt=0, le=10000)
    # Live scores only, for a ride from one point to another: score one cell of every block of 7 first, then every cell of the
    # blocks the routes cross, and estimate the rest from their neighbours (sampling.py). "fast" scores about 28 % of the cells
    # and gives routes a little worse, "careful" about 64 % and gives routes as good as with every cell scored.
    sampling: Literal["off", "fast", "careful"] = "off"

    @model_validator(mode="after")
    def _a_ride(self):
        # A destination where the origin is means "back to where I started": with a length or stops that is a loop. Without
        # either, the destination stays and prepare answers need_loop_length.
        if self.destination is not None and (self.loop_m is not None or self.via):
            kx, ky = road_graph.metres_per_degree(self.origin.lat)
            if math.hypot((self.destination.lon - self.origin.lon) * kx, (self.destination.lat - self.origin.lat) * ky) <= SAME_PLACE_M:
                self.destination = None
        if self.loop_m is not None:
            if self.destination is not None or self.via:
                raise ValueError("loop_m is a loop from the origin alone: leave out destination and via")
        elif self.destination is None and not self.via:
            raise ValueError("give a destination, via points or loop_m")
        return self

    def points(self) -> list[tuple[float, float]] | None:
        """(lon, lat) of the start, the via points and the end of a ride through points; None for a plain ride from the origin
        to the destination and for a loop from a length."""
        if self.loop_m is not None or (not self.via and self.destination is not None):
            return None
        end = self.destination or self.origin
        return [(p.lon, p.lat) for p in (self.origin, *self.via, end)]


class RouteRequest(RoutePlanRequest):
    text: str = Field(default="", max_length=2000)
    # The ride's id in the app: live scores are kept for it a while (ride_scores.py), so its chosen route can be changed
    # with a follow-up message (POST /route/refine) without scoring the cells again
    ride_id: str | None = Field(default=None, max_length=128)
    # A photo of a place: by default the rider wants places like it, the text can say otherwise ("not like this") or add to
    # it. A data URL of a JPEG, PNG or WebP image (preference_parser.read_image). Gemini reads it with the text into the
    # same weights; the cells are still scored from aerial imagery alone.
    image: str | None = Field(default=None, max_length=preference_parser.IMAGE_MAX_CHARS)
    # A message typed before a route is ticked (POST /route/stream only): decide what it is for first, in the same Gemini
    # call that reads the wish (preference_parser.get_triage). A question ends the reply after the understood event (the app
    # asks the advisor), and so does a wish that builds on the routes on the map (earlier_text / earlier: the wish they were
    # planned for) while none is ticked: the app asks whether to plan a new set (send it back as wish) or to tick a route.
    triage: bool = False
    earlier_text: str = Field(default="", max_length=4000)
    earlier: Preference = Field(default_factory=Preference)
    # A wish understood already (an understood event): planned as it is, the text is not read again. Its length ("shorter",
    # "longer") changes the ride's limits for this set (RouteResponse.planned_with).
    wish: Wish | None = None

    @field_validator("image")
    @classmethod
    def _a_photo(cls, value):
        if value is not None:
            preference_parser.read_image(value)         # a ValueError is a 422 that says what is wrong
        return value


class Limits(BaseModel):
    """The limits a set of routes was planned with: the request's (None: the defaults), or changed by a wish for a shorter or
    longer ride. The app sends them with the later requests of that set (POST /route/refine), so the same area is used."""
    max_detour: float | None = None
    max_extra_m: float | None = None
    loop_m: float | None = None


class RouteGeometry(BaseModel):
    type: Literal["LineString"] = "LineString"
    coordinates: list[tuple[float, float]] = Field(min_length=2)    # GeoJSON order: (lon, lat)


class RoadConditions(BaseModel):
    """What OpenStreetMap records about a route's streets. Shares are of the route's length; untagged parts are unknown."""
    speed_limit_mapped: float = Field(ge=0, le=1)
    speed_limit_max_mph: float | None = None
    over_25mph: float = Field(ge=0, le=1)
    lit: float = Field(ge=0, le=1)
    unlit: float = Field(ge=0, le=1)
    bike_path: float = Field(ge=0, le=1, description="Away from cars")
    bike_lane: float = Field(ge=0, le=1)
    shared_lane: float = Field(ge=0, le=1, description="Only painted sharrows")
    unpaved: float = Field(ge=0, le=1)
    surface_mapped: float = Field(ge=0, le=1)
    traffic_lights: int = Field(ge=0)
    against_one_way_m: int = Field(ge=0, description="Metres ridden against a one-way street: the search keeps to them, except a short walk with the bike near the start and the end")
    restricted_turns: int = Field(ge=0, description="Turns along the route that are signed as not allowed")


class Spot(BaseModel):
    """A place along a route that fits the preference well: where the app can show a street photo."""
    lat: float
    lon: float
    match: float = Field(ge=0, le=1, description="How well the road there fits the preference (1 = fully)")
    along_m: float = Field(ge=0, description="Metres from the start of the route")
    facing: float | None = Field(default=None, ge=0, lt=360, description="Degrees clockwise from north toward what the "
                                 "rider asked for beside the road there (the water, the trees), or null (sights.py)")


class Scenery(BaseModel):
    """One dimension along a route, on the model's yardstick (api/scenery.py): what the advisor answers "any grass?" from."""
    level: float = Field(ge=0, le=1, description="Length-weighted mean along the route: 0 = the yardstick's 2nd percentile, 1 = its 98th")
    high_share: float = Field(ge=0, le=1, description="Share of the route where it is high (scenery.HIGH or more)")
    stretches: list[tuple[float, float]] = Field(default=[], description="Where it is high: [from, to] metres from the start")


class RouteOption(BaseModel):
    kind: RouteKind
    geometry: RouteGeometry
    distance_m: float = Field(ge=0)
    detour: float = Field(description="Extra length over the shortest route as a fraction (0.12 = 12 % longer)")
    match: float = Field(ge=0, le=1, description="Share of the route that fits the preference (1 = all of it)")
    close_to_self: float | None = Field(default=None, ge=0, le=1, description="A ride through points or a loop: the share of it "
                                        "that runs within 150 m of another part of the ride (outside the points where the parts meet)")
    roundness: float | None = Field(default=None, ge=0, description="A loop: how round it is, 4 pi area / length^2 (a circle is 1, "
                                    "a square 0.79, an out-and-back 0)")
    alternative: bool = Field(default=False, description="True for an option that is no better than another route on both length and match "
                                                         "(for example the shortest route): it only offers other streets")
    profile: dict[str, float] = Field(description="Mean predicted score along the route for each dimension the user cares about")
    conditions: RoadConditions | None = None
    scenery: dict[str, Scenery] = Field(default={}, description="Every dimension along the route (api/scenery.py); none "
                                        "when the route's cells were not scored (a route planned without a wish)")
    spots: list[Spot] = Field(default=[], description="Up to SPOTS_MAX places along the route that fit the preference best, "
                              "best first and spread out; none without a preference or without scores")


class RouteCandidate(BaseModel):
    """One route found while searching; kind is set when it was offered as an option."""
    detour: float
    match: float
    kind: RouteKind | None


class RoutePlan(BaseModel):
    region_id: str
    shortest: RouteOption
    cells: list[str]                   # H3 cells that will be predicted, nearest to the shortest route first


class RouteResponse(BaseModel):
    region_id: str
    geometry: RouteGeometry            # the recommended route, for clients that show a single route
    distance_m: float = Field(ge=0)
    routes: list[RouteOption]          # the shortest route first, then the distinct preference-based options
    recommended: RouteKind
    weights: list[DimensionWeight]     # what was understood from the text (empty without a preference)
    must_have: list[str]
    intensity: float                   # 0 to 1: how strongly the user wants it
    used_fallback: bool
    candidates: list[RouteCandidate]   # every distinct route found, to show the length / match trade-off
    max_detour: float                  # the largest extra length allowed, as a fraction of the shortest route
    improved: bool                     # at least one option fits the preference better than the shortest route
    # Fewer than MIN_SCORED_SHARE of the cells have a score (a place not scored yet): only the shortest route, by distance
    too_few_scores: bool = False
    area_mean: dict[str, float]        # mean score of each dimension the user cares about on the colours' scale (sample or ride)
    cells_scored: int
    cells_without_score: int
    timings_ms: dict[str, float]
    planned_with: Limits | None = None  # the limits these routes were planned with (a planned ride; a refine has none)


def _scores_matrix(predictions) -> np.ndarray:
    # Cells the Model Service could not score become NaN rows.
    rows = [[np.nan] * len(DIMENSION_NAMES) if p.scores is None else [p.scores[name] for name in DIMENSION_NAMES]
            for p in predictions]
    return np.array(rows, dtype=float).reshape(-1, len(DIMENSION_NAMES))


def _precomputed(request: RoutePlanRequest, cells) -> list:
    """What is known about these cells before asking the Model Service: the scores computed in advance (none when the rider
    asked for live scores), and the cells without an aerial tile, which the Model Service cannot score: they stay without a
    score instead of being sent."""
    net = network.serving(request.region_id)
    found = net.precomputed(regions.MODEL_RUN_ID, cells) if request.score_source == "precomputed" else []
    have = net.imagery(cells)
    return found + [TileScore(h3_index=c, scores=None, status="not_downloaded") for c in cells if c not in have]


def graph_for(region_id: str, start, end, max_detour=None, max_extra_m=None) -> road_graph.Graph:
    """The road graph a ride from start to end (lon, lat) is planned on: the tiles of the region's network around the ride
    (network.Network.area). UnknownGraphError when no network serves the region, NoRouteError when a point is outside it."""
    return network.serving(region_id).area(start, end, max_detour, max_extra_m)


def _vector(preference) -> np.ndarray:
    return np.array(list(preference.as_vector().values())) if preference else np.zeros(len(DIMENSION_NAMES))


# One ride makes several calls for the same points: /route/plan when they are placed, /route/prescore, /route/stream once the
# ride is described, then /route/refine for each follow-up. They share one prepare, kept this long after its last use (per
# API instance).
PREPARED_KEEP_S = 900
PREPARED_MAX = 16
PREPARED_MAX_NODES = network.MAX_NODES          # the graphs the kept rides hold, counted once each (the newest always stays)
_prepared: OrderedDict = OrderedDict()          # (region, points, limits) -> (when, graph, Prepared)
_prepared_lock = threading.Lock()


def _kept_nodes() -> int:
    return sum(g.n for g in {id(g): g for _, g, _ in _prepared.values()}.values())


def clear_prepared() -> None:
    with _prepared_lock:
        _prepared.clear()


def prepare_key(request: RoutePlanRequest) -> tuple:
    """What the prepared graph of a ride depends on: its region, points and limits."""
    start = (request.origin.lon, request.origin.lat)
    end = (request.destination.lon, request.destination.lat) if request.destination else None
    through = request.points()
    return (request.region_id, start, end, tuple(through) if through else None, request.loop_m, request.max_detour, request.max_extra_m)


def prepare(request: RoutePlanRequest):
    """Load the graph and compute the shortest route and the detour ellipse; raises UnknownGraphError / NoRouteError.
    A ride's later calls with the same points and limits reuse the result, kept PREPARED_KEEP_S after its last use."""
    started = time.perf_counter()
    start = (request.origin.lon, request.origin.lat)
    end = (request.destination.lon, request.destination.lat) if request.destination else None
    through = request.points()
    key = prepare_key(request)
    with _prepared_lock:
        kept = _prepared.get(key)
        if kept and time.monotonic() - kept[0] > PREPARED_KEEP_S:
            del _prepared[key]
            kept = None
        elif kept:                              # used again: kept longer, and the last to go
            _prepared[key] = (time.monotonic(), *kept[1:])
            _prepared.move_to_end(key)
    if kept:
        _, graph, prep = kept
    else:
        net = network.serving(request.region_id)
        if request.loop_m is not None:
            graph = net.area_loop(start, request.loop_m)
            prep = route_search.prepare_loop(graph, start, request.loop_m)
        elif through:
            graph = net.area_through(through, request.max_detour, request.max_extra_m)
            prep = route_search.prepare_through(graph, through, request.max_detour, request.max_extra_m)
        else:
            graph = graph_for(request.region_id, start, end, request.max_detour, request.max_extra_m)
            prep = route_search.prepare(graph, start, end, request.max_detour, request.max_extra_m)
        graph = prep.graph                      # the ride's own view of the graph (road_graph.walking)
        with _prepared_lock:
            _prepared[key] = (time.monotonic(), graph, prep)
            _prepared.move_to_end(key)
            while len(_prepared) > PREPARED_MAX or (len(_prepared) > 1 and _kept_nodes() > PREPARED_MAX_NODES):
                _prepared.popitem(last=False)
    record_fields(prepare_reused=kept is not None)
    # a copy: the kept Prepared is shared by the ride's calls, each with its own time
    return graph, dataclasses.replace(prep, prepare_ms=round((time.perf_counter() - started) * 1000, 1))


def _shortest_option(graph, prep, match: float = 0.0) -> RouteOption:
    return RouteOption(kind="shortest", geometry=RouteGeometry(coordinates=graph.route_coords(prep.base_nodes, prep.base_edges)),
                       distance_m=round(prep.base_length, 1), detour=0.0, match=match, profile={},
                       close_to_self=None if not prep.anchors else round(prep.base_shape[0], 4),
                       roundness=None if not prep.anchors or prep.base_shape[1] is None else round(prep.base_shape[1], 4))


def plan(request: RoutePlanRequest) -> RoutePlan:
    graph, prep = prepare(request)
    return RoutePlan(region_id=request.region_id, shortest=_shortest_option(graph, prep), cells=prep.cell_ids(graph))


# Below this share of cells with a score, the preference cannot tell routes apart (a cell without a score counts as neutral):
# the search is skipped and the shortest route is given. Every routed regression case has at least 63 % (Worcester).
MIN_SCORED_SHARE = 0.2


# A whole new set for a shorter or longer ride (a wish typed while no route is ticked): the ride's detour limits, or a loop's
# length, times these, from the limits of the set on the map (its planned_with), so "shorter" twice is shorter still
REPLAN_SHORTER, REPLAN_LONGER = 0.5, 1.6
LOOP_SHORTER, LOOP_LONGER = 0.75, 1.33
MIN_DETOUR, MIN_EXTRA_M = 0.05, 200.0       # "shorter" never goes below these; "longer" stops at the request's own bounds


def with_length(request: RouteRequest, length: str) -> RouteRequest:
    """The request with its limits changed for a "shorter" or "longer" set of routes; the same request for "same"."""
    if length == "same":
        return request
    shorter = length == "shorter"
    if request.loop_m is not None:
        # whole kilometres, as the length slider sets them (the frontend shows the new length on it)
        loop_m = round(request.loop_m * (LOOP_SHORTER if shorter else LOOP_LONGER) / 1000) * 1000
        return request.model_copy(update={"loop_m": float(min(max(loop_m, loops.MIN_LOOP_M), loops.MAX_LOOP_M))})
    factor = REPLAN_SHORTER if shorter else REPLAN_LONGER
    detour = (route_search.MAX_DETOUR if request.max_detour is None else request.max_detour) * factor
    extra = (route_search.MAX_EXTRA_M if request.max_extra_m is None else request.max_extra_m) * factor
    return request.model_copy(update={"max_detour": round(min(max(detour, MIN_DETOUR), 1.0), 3),
                                      "max_extra_m": float(round(min(max(extra, MIN_EXTRA_M), 10000.0)))})


def _run(request: RouteRequest, graph, prep, emit) -> RouteResponse | None:
    """Do the whole job, calling emit(event) with progress events (see stream()). None: the message was not a wish to plan
    now (request.triage: a question, or a change to the routes on the map while none is ticked), said in the understood event.

    Only the cells under the detour ellipse are scored (route_search.detour_limit). If the preference does not give three
    different routes inside it, routes that merely take other streets fill the list."""
    timings, last = {"prepare": prep.prepare_ms}, time.perf_counter()

    def lap(name):
        nonlocal last
        now = time.perf_counter()
        timings[name] = round((now - last) * 1000, 1)
        last = now

    text = request.text.strip()
    image = request.image
    # A wish understood already, or a message typed while no route is ticked, whose purpose is decided first (triage): the
    # wish is known before anything is scored, so a question never wakes the Model Service. Otherwise parse() reads the text
    # while the cells are scored.
    known, length = None, "same"
    if request.wish is not None:
        known, length = AgentResult(preference=request.wish.preference(), attempts=[], used_fallback=False), request.wish.length
    elif request.triage and (text or image):
        decided = (preference_parser.get_triage(text, request.earlier_text, request.earlier, image=image) if image
                   else preference_parser.get_triage(text, request.earlier_text, request.earlier))
        triage, on_map = decided.triage, bool(request.earlier_text.strip() or request.earlier.weights)
        # answer: a question, for the advisor; confirm: a change to the routes on the map, but none is ticked (plan a new set
        # with this wish, or tick a route and change that one); plan: the routes are planned now, in this reply
        next_step = "answer" if triage.intent == "question" else "confirm" if triage.builds_on and on_map else "plan"
        # shorter or longer than the routes on the map; with none yet there is nothing to compare with (and a loop keeps the
        # length the rider set)
        length = triage.length if on_map else "same"
        preference = triage.preference()
        emit({"type": "understood", "intent": triage.intent, "builds_on": triage.builds_on, "next": next_step,
              "weights": [w.model_dump() for w in preference.weights if w.weight != 0], "must_have": list(preference.must_have),
              "intensity": round(route_search.split_preference(_vector(preference))[1], 3), "length": length,
              "unsupported": list(triage.unsupported), "used_fallback": decided.used_fallback,
              # a question that needs a route (the weather, the sunset, ...): the app keeps it until a route is ticked
              "route_topic": triage.route_topic if triage.intent == "question" else "none"})
        lap("triage")
        record_fields(triage_intent=triage.intent, triage_next=next_step)
        if next_step != "plan":
            record_fields(timings_ms=timings)
            return None
        known = AgentResult(preference=preference, attempts=decided.attempts, used_fallback=decided.used_fallback)
    if length != "same":                    # a shorter or longer set: the area the new limits reach
        request = with_length(request, length)
        graph, prep = prepare(request)
        timings["prepare"] = round(timings["prepare"] + prep.prepare_ms, 1)
        last = time.perf_counter()

    # What "good" is measured against, for live and precomputed scores alike: the model's own yardstick (api/yardstick.py).
    # It does not depend on the place or the ride, so each batch is coloured once, as soon as it is back.
    reference = yardstick.current()
    scores: dict[str, np.ndarray] = {}      # raw scores of every cell asked for so far (NaN row = no prediction)
    parsing, streamed = None, False

    def colours(ids, mismatch):
        return [[c, None if np.isnan(m) else round(1 - float(m), 3)] for c, m in zip(ids, mismatch)]

    def predict(cell_ids):
        """Predict the cells that have no scores yet; a finished batch is stored and coloured as soon as it is back."""
        new = [c for c in cell_ids if c not in scores]
        if not new:
            return
        done = 0

        def on_batch(rows):
            nonlocal streamed, done
            matrix = _scores_matrix(rows)
            for row, vector in zip(rows, matrix):
                scores[row.h3_index] = vector
            done += len(rows)
            preference = parsing.result().preference         # colours need the preference (usually ready before the first batch)
            direction, intensity = route_search.split_preference(_vector(preference))
            must_have = [DIMENSION_NAMES.index(name) for name in preference.must_have]
            values = []
            if intensity > 0:           # a fixed scale: each cell is coloured once, as its batch comes back
                values = colours([row.h3_index for row in rows], route_search.cell_mismatch(matrix, direction, must_have, reference))
            streamed = streamed or bool(values)
            emit({"type": "cells", "values": values, "done": done})

        rows = score_cache.predict(new, on_batch, _precomputed(request, new), cache=request.score_source != "live")
        for row, vector in zip(rows, _scores_matrix(rows)):      # the same rows again, in case the client does not report batches
            scores[row.h3_index] = vector

    def predict_all(cell_ids):
        """Predict the ride's cells: all of them, or with sampling.py (live scores of a ride from one point to another) one
        cell of every block first and then the blocks the routes cross; the cells left are estimated from their neighbours."""
        if not (request.sampling != "off" and request.score_source == "live" and sampling.sampled(prep)):
            predict(cell_ids)
            return
        usable = network.serving(request.region_id).imagery(cell_ids)       # only cells with an aerial tile can be scored
        first = sampling.first_pass(cell_ids, usable)
        predict([c for c in cell_ids if c not in usable] + first)
        preference = parsing.result().preference
        weights, must = _vector(preference), [DIMENSION_NAMES.index(name) for name in preference.must_have]
        sent = len(first)
        if route_search.split_preference(weights)[1] > 0:             # a cheap look at the routes on the estimates, then score where they run
            guess = sampling.fill(cell_ids, scores, usable)
            X = np.array([guess.get(c, scores.get(c, np.full(len(DIMENSION_NAMES), np.nan))) for c in cell_ids]).reshape(-1, len(DIMENSION_NAMES))
            edge_mis = route_search._measure(graph, prep, X, weights, must, reference)[2]
            more = [c for c in sampling.whole_blocks(cell_ids, usable, graph, sampling.look(graph, prep, edge_mis, request.sampling == "careful")) if c not in scores]
            predict(more)
            sent += len(more)
        estimates = sampling.fill(cell_ids, scores, usable)
        predict([c for c in cell_ids if c not in scores and c not in estimates])      # nothing scored to estimate from: score them
        scores.update(estimates)
        record_fields(sampled_cells=sent, estimated_cells=len(estimates))
        direction, intensity = route_search.split_preference(weights)
        if estimates and intensity > 0:            # the estimated cells get their colour now (the scored ones had theirs by batch)
            ids = list(estimates)
            values = colours(ids, route_search.cell_mismatch(np.array([estimates[c] for c in ids]), direction, must, reference))
            emit({"type": "cells", "values": values, "done": len(scores)})

    def parse():
        result = known or (preference_parser.get_preference(text, image=image) if image else preference_parser.get_preference(text))
        preference = result.preference
        emit({"type": "preference", "weights": [w.model_dump() for w in preference.weights if w.weight != 0],
              "must_have": list(preference.must_have), "intensity": round(route_search.split_preference(_vector(preference))[1], 3),
              "used_fallback": result.used_fallback})
        return result

    parsed = None
    if text or image or known is not None:
        emit({"type": "start", "cells_total": len(prep.cells)})
        # The cells under the ellipse do not depend on the text, so the Model Service starts at once, in parallel with Gemini.
        with ThreadPoolExecutor(max_workers=2) as pool:
            parsing = pool.submit(copy_context().run, parse)
            predicting = pool.submit(copy_context().run, predict_all, prep.cell_ids(graph))
            parsed = parsing.result()
            predicting.result()
    lap("parse_and_predict")

    preference = parsed.preference if parsed else None
    weights = _vector(preference)
    must_have = [DIMENSION_NAMES.index(name) for name in preference.must_have] if preference else []
    scored = bool(scores)

    def matrix_for(p):
        ids = p.cell_ids(graph)
        return np.array([scores[c] for c in ids]).reshape(-1, len(DIMENSION_NAMES)) if scored else np.full((len(ids), len(DIMENSION_NAMES)), np.nan)

    X = matrix_for(prep)
    scored_share = float((~np.isnan(X).any(axis=1)).mean()) if scored and len(X) else 0.0
    too_few_scores = scored and scored_share < MIN_SCORED_SHARE
    if too_few_scores:          # nothing to tell routes apart: the shortest route, measured, and no search
        result = route_search.shortest_only(graph, prep, X, weights, must_have, reference)
    else:
        result = route_search.search(graph, prep, X, weights, must_have, reference, add_alternatives=True)
    if scored and not streamed and result.intensity > 0:
        # Colours that were not sent while scoring (a client that does not report batches): every cell at once
        emit({"type": "cells", "values": colours([graph.cell_list[i] for i in prep.cells], result.mismatch), "done": len(scores)})
    lap("search")

    cared = [i for i in range(len(DIMENSION_NAMES)) if weights[i] != 0]
    edge_mis = None
    if scored and result.intensity > 0:         # how well each road fits, to pick the places along a route worth a photo
        cell_mis = np.full(len(graph.cell_list), np.nan)
        cell_mis[prep.cells] = result.mismatch
        edge_mis = route_search.edge_mismatch(graph, cell_mis)
    looks = sights.Sights(graph, prep.cells, X, weights, reference) if edge_mis is not None else None

    def option(kind, candidate):
        return route_option(graph, prep, X if scored else None, cared, edge_mis, kind, candidate, prep.base_length,
                            reference, looks)

    routes = [option("shortest", result.shortest)] + [option(kind, c) for kind, c in result.options.items()]
    for r in routes[1:]:        # an option that another route (the shortest one included) beats on length and on match only offers other streets
        r.alternative = any(o is not r and o.distance_m <= r.distance_m and o.match >= r.match - route_search.MIN_GAIN for o in routes)
    chosen = next(r for r in routes if r.kind == result.recommended)
    kind_of = {id(c): kind for kind, c in result.options.items()} | {id(result.shortest): "shortest"}
    candidates = [RouteCandidate(detour=round(c.length_m / prep.base_length - 1, 4), match=round(c.match, 4), kind=kind_of.get(id(c)))
                  for c in result.candidates]
    area_mean = {DIMENSION_NAMES[i]: round(float(reference[:, i].mean()), 4) for i in cared}      # the yardstick's typical cell
    lap("response")

    if request.ride_id and request.score_source == "live" and scored:    # for the ride's follow-up messages (POST /route/refine)
        ride_scores.keep((request.ride_id, prepare_key(request)), scores)

    # one log line per request with where the time went: prepare, parse_and_predict, search, response (ms)
    record_fields(cell_count=len(scores), route_count=len(routes), used_fallback=parsed.used_fallback if parsed else False,
                  scored_share=round(scored_share, 3), too_few_scores=too_few_scores, timings_ms=timings)
    return RouteResponse(
        region_id=request.region_id, geometry=chosen.geometry, distance_m=chosen.distance_m, routes=routes,
        recommended=result.recommended, weights=[w for w in (preference.weights if preference else []) if w.weight != 0],
        must_have=list(preference.must_have) if preference else [], intensity=round(result.intensity, 3),
        used_fallback=parsed.used_fallback if parsed else False, candidates=candidates, max_detour=prep.max_detour,
        improved=result.improved, too_few_scores=too_few_scores, area_mean=area_mean,
        cells_scored=len(prep.cells) if scored else 0,
        cells_without_score=int(np.isnan(X).any(axis=1).sum()) if scored else 0, timings_ms=timings,
        planned_with=Limits(max_detour=request.max_detour, max_extra_m=request.max_extra_m, loop_m=request.loop_m))


def route_option(graph, prep, X, cared, edge_mis, kind, candidate, base_length, reference, sights=None) -> RouteOption:
    """A route as the app shows it. X: the raw scores of prep.cells (None without scores); cared: the dimensions the rider
    cares about (their profile along the route); edge_mis: how well each road fits (None: no spots); base_length: what the
    detour is measured from (the shortest route, or the original route of a refine); reference: the model's yardstick, which
    the scenery along the route is measured on; sights: which way to look from each spot (sights.Sights, None: no facing)."""
    values = route_search.profile(graph, prep.cells, X, candidate.edges, cared) if X is not None else {}
    return RouteOption(
        kind=kind, geometry=RouteGeometry(coordinates=graph.route_coords(candidate.nodes, candidate.edges)),
        distance_m=round(candidate.length_m, 1), detour=round(candidate.length_m / base_length - 1, 4),
        match=round(candidate.match, 4), profile={DIMENSION_NAMES[i]: round(v, 4) for i, v in values.items()},
        conditions=graph.conditions(candidate.nodes, candidate.edges),
        scenery={} if X is None else scenery.along(graph, prep.cells, X, candidate.edges, reference),
        close_to_self=None if candidate.close is None else round(candidate.close, 4),
        roundness=None if candidate.roundness is None else round(candidate.roundness, 4),
        spots=[] if edge_mis is None else [Spot(lon=round(lo, 6), lat=round(la, 6), match=round(m, 4), along_m=round(a, 1),
                                                facing=sights.facing(lo, la) if sights else None)
                                           for lo, la, m, a in route_search.spots(graph, candidate.edges, edge_mis)])


def plan_route(request: RouteRequest) -> RouteResponse:
    """POST /route: one answer, so the text is always planned as a wish (no triage; a wish sent along is used as it is)."""
    graph, prep = prepare(request)
    return _run(request.model_copy(update={"triage": False}), graph, prep, lambda event: None)


def error_status(exc: Exception) -> int:
    if isinstance(exc, model_client.ModelTimeoutError):
        return 504
    return 502 if isinstance(exc, model_client.ModelServiceError) else 500


def ndjson(work, status_of=None):
    """Run work(emit) in a thread and yield every event it emits as a line of JSON. An exception becomes an error event
    {status, detail} (the HTTP status is already sent); status_of(exc) -> (status, extra fields) can say more than
    error_status does."""
    events: queue.Queue = queue.Queue()

    def run():
        try:
            work(events.put)
        except Exception as exc:  # reported to the client as an event because the HTTP status is already sent
            status, extra = status_of(exc) if status_of else (error_status(exc), {})
            record_fields(error_type=type(exc).__name__, stream_status_code=status)
            events.put({"type": "error", "status": status, "detail": str(exc) or exc.__class__.__name__, **extra})
        finally:
            events.put(None)

    threading.Thread(target=copy_context().run, args=(run,), daemon=True).start()
    while (event := events.get()) is not None:
        yield json.dumps(event, separators=(",", ":")) + "\n"


def status_of(exc: Exception) -> tuple[int, dict]:
    """The HTTP status of an error inside the stream (a shorter or longer set prepares its area there), and its code."""
    if isinstance(exc, road_graph.NoRouteError):
        return 422, {"code": exc.code, **exc.info}
    if isinstance(exc, road_graph.UnknownGraphError):
        return 404, {}
    if isinstance(exc, regions.RegionLoadError):
        return 503, {}
    return error_status(exc), {}


def stream(request: RouteRequest, graph, prep):
    """Yield newline-delimited JSON events while the route is being planned.

    Events: with request.triage, first understood {intent: wish | question, builds_on, next: plan | answer | confirm, weights,
    must_have, intensity, length, unsupported, used_fallback, route_topic: none | weather | sunset | hills | traffic | time
    (a question that needs a ticked route)}, which ends the reply unless next is plan (see _run). Then
    start {cells_total}, preference {weights, must_have, intensity, used_fallback},
    cells {values: [[h3_index, match or null], ...], done} (match 0 = poor, 1 = good; one per finished batch, done = cells
    back so far; the batch's own cells, each coloured once, none without a preference),
    then result {...RouteResponse} or error {status, detail, code?}."""
    def work(emit):
        response = _run(request, graph, prep, emit)
        if response is not None:
            emit({"type": "result", **response.model_dump()})
    return ndjson(work, status_of)


def score_stream(request: RoutePlanRequest, graph, prep):
    """Score the cells of a pair of points before the rider has described the ride, so planning finds them ready.

    Events: start {cells_total}, progress {done, total} per finished batch, then done {cells_total} or error {status, detail}.
    The cells are the same ones stream() will need: the search area depends only on the two points."""
    cells = prep.cell_ids(graph)

    def work(emit):
        emit({"type": "start", "cells_total": len(cells)})
        done = [0]

        def on_batch(rows):
            done[0] += len(rows)
            emit({"type": "progress", "done": done[0], "total": len(cells)})

        score_cache.predict(cells, on_batch, _precomputed(request, cells), cache=request.score_source != "live")
        emit({"type": "done", "cells_total": len(cells)})

    return ndjson(work)
