"""Route planning: request/response contract and the orchestration of preference parsing, prediction and search.

Three entry points share one implementation:
  plan()        shortest route and the cells that will be predicted (instant, needs no text)
  plan_route()  the full result in one response
  stream()      the same work as plan_route(), reported as events while it runs (newline-delimited JSON)
"""
import dataclasses
import json
import queue
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from api import model_client, network, preference_parser, regions, road_graph, route_search, score_cache
from api.schemas import DIMENSION_NAMES, DimensionWeight, TileScore
from api.logging import record_fields

RouteKind = Literal["shortest", "efficient", "balanced", "preferred"]


class Coordinate(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class RoutePlanRequest(BaseModel):
    origin: Coordinate
    destination: Coordinate
    region_id: str = Field(max_length=100)   # the region the two points are in: no region is the default
    # precomputed: the region's scores computed in advance (instant); live: the Model Service scores the cells now
    score_source: Literal["precomputed", "live"] = "precomputed"
    # How much longer than the shortest route the options may be: a share of it and metres, the smaller one wins
    # (default route_search.MAX_DETOUR and MAX_EXTRA_M). Larger values search, and score, a larger area.
    max_detour: float | None = Field(default=None, gt=0, le=1)
    max_extra_m: float | None = Field(default=None, gt=0, le=10000)


class RouteRequest(RoutePlanRequest):
    text: str = Field(default="", max_length=2000)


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
    against_one_way_m: int = Field(ge=0, description="Metres ridden against a one-way street (the search does not obey them)")
    restricted_turns: int = Field(ge=0, description="Turns along the route that are signed as not allowed")


class RouteOption(BaseModel):
    kind: RouteKind
    geometry: RouteGeometry
    distance_m: float = Field(ge=0)
    detour: float = Field(description="Extra length over the shortest route as a fraction (0.12 = 12 % longer)")
    match: float = Field(ge=0, le=1, description="Share of the route that fits the preference (1 = all of it)")
    alternative: bool = Field(default=False, description="True for an option that is no better than another route on both length and match "
                                                         "(for example the shortest route): it only offers other streets")
    profile: dict[str, float] = Field(description="Mean predicted score along the route for each dimension the user cares about")
    conditions: RoadConditions | None = None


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


def _scores_matrix(predictions) -> np.ndarray:
    # Cells the Model Service could not score become NaN rows.
    rows = [[np.nan] * len(DIMENSION_NAMES) if p.scores is None else [p.scores[name] for name in DIMENSION_NAMES]
            for p in predictions]
    return np.array(rows, dtype=float).reshape(-1, len(DIMENSION_NAMES))


def _precomputed(request: RoutePlanRequest, cells) -> list:
    """What is known about these cells before asking the Model Service: the scores computed in advance (none when the rider
    asked for live scores), and, on a network, the cells without an aerial tile, which the Model Service cannot score: they
    stay without a score instead of being sent."""
    net = network.of_region(request.region_id)
    if net is None:
        return regions.precomputed(request.region_id, cells) if request.score_source == "precomputed" else []
    found = net.precomputed(regions.MODEL_RUN_ID, cells) if request.score_source == "precomputed" else []
    have = net.imagery(cells)
    return found + [TileScore(h3_index=c, scores=None, status="not_downloaded") for c in cells if c not in have]


def graph_for(region_id: str, start, end, max_detour=None, max_extra_m=None) -> road_graph.Graph:
    """The road graph a ride from start to end (lon, lat) is planned on: on a network, the tiles around the ride
    (network.Network.area); otherwise the region's whole graph. NoRouteError when a point is outside it."""
    net = network.of_region(region_id)
    if net is not None:
        return net.area(start, end, max_detour, max_extra_m)
    graph = road_graph.load(region_id)
    road_graph.check_covered(graph, start, end)
    return graph


def _vector(preference) -> np.ndarray:
    return np.array(list(preference.as_vector().values())) if preference else np.zeros(len(DIMENSION_NAMES))


# One ride makes up to three calls for the same two points: /route/plan when they are placed, /route/prescore, then
# /route/stream once the ride is described. They share one prepare for this long (per API instance).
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


def prepare(request: RoutePlanRequest):
    """Load the graph and compute the shortest route and the detour ellipse; raises UnknownGraphError / NoRouteError.
    A ride's later calls with the same points and limits reuse the result (PREPARED_KEEP_S)."""
    started = time.perf_counter()
    start, end = (request.origin.lon, request.origin.lat), (request.destination.lon, request.destination.lat)
    key = (request.region_id, start, end, request.max_detour, request.max_extra_m)
    with _prepared_lock:
        kept = _prepared.get(key)
        if kept and time.monotonic() - kept[0] > PREPARED_KEEP_S:
            del _prepared[key]
            kept = None
    if kept:
        _, graph, prep = kept
    else:
        graph = graph_for(request.region_id, start, end, request.max_detour, request.max_extra_m)
        prep = route_search.prepare(graph, start, end, request.max_detour, request.max_extra_m)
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
                       distance_m=round(prep.base_length, 1), detour=0.0, match=match, profile={})


def plan(request: RoutePlanRequest) -> RoutePlan:
    graph, prep = prepare(request)
    return RoutePlan(region_id=request.region_id, shortest=_shortest_option(graph, prep), cells=prep.cell_ids(graph))


def baseline(region_id: str) -> np.ndarray | None:
    """What a cell's scores are measured against (route_search.cell_mismatch): on a network, its fixed sample of cells
    scored by the current model; on a region's own graph, every cell of the region scored in advance."""
    net = network.of_region(region_id)
    return net.baseline(regions.MODEL_RUN_ID) if net is not None else regions.baseline(region_id)


# Live scores are the only scores known for an area, so they are measured against the cells of the ride scored so far,
# and every coloured cell is coloured again as more come back. The first colours wait for LIVE_MIN_CELLS cells with a
# score (or every cell back, in a small area): fewer give a scale that jumps. A full recolour is sent at most every
# LIVE_RECOLOUR_S seconds; the last one, with every cell back, always goes out.
LIVE_MIN_CELLS = 300
LIVE_RECOLOUR_S = 1.0
# Below this share of cells with a score, the preference cannot tell routes apart (a cell without a score counts as neutral):
# the search is skipped and the shortest route is given. Every routed regression case has at least 63 % (Worcester).
MIN_SCORED_SHARE = 0.2


def _run(request: RouteRequest, graph, prep, emit) -> RouteResponse:
    """Do the whole job, calling emit(event) with progress events (see stream()).

    Only the cells under the detour ellipse are scored (route_search.detour_limit). If the preference does not give three
    different routes inside it, routes that merely take other streets fill the list."""
    timings, last = {"prepare": prep.prepare_ms}, time.perf_counter()

    def lap(name):
        nonlocal last
        now = time.perf_counter()
        timings[name] = round((now - last) * 1000, 1)
        last = now

    # What "good" is measured against: precomputed scores against the area's fixed sample; live scores (and an area
    # without a sample) against the cells of this ride scored so far.
    reference = None if request.score_source == "live" else baseline(request.region_id)
    text = request.text.strip()
    scores: dict[str, np.ndarray] = {}      # raw scores of every cell asked for so far (NaN row = no prediction)
    parsing, streamed, pending = None, False, False

    def colours(ids, mismatch):
        return [[c, None if np.isnan(m) else round(1 - float(m), 3)] for c, m in zip(ids, mismatch)]

    def predict(cell_ids):
        """Predict the cells that have no scores yet; a finished batch is stored and coloured as soon as it is back."""
        new = [c for c in cell_ids if c not in scores]
        if not new:
            return
        done, with_score, sent_at = 0, 0, -np.inf

        def on_batch(rows):
            nonlocal streamed, pending, done, with_score, sent_at
            matrix = _scores_matrix(rows)
            for row, vector in zip(rows, matrix):
                scores[row.h3_index] = vector
            done += len(rows)
            with_score += int((~np.isnan(matrix).any(axis=1)).sum())
            preference = parsing.result().preference         # colours need the preference (usually ready before the first batch)
            direction, intensity = route_search.split_preference(_vector(preference))
            must_have = [DIMENSION_NAMES.index(name) for name in preference.must_have]
            values = []
            if intensity > 0 and reference is not None:
                # A fixed scale: each cell is coloured once, as its batch comes back
                values = colours([row.h3_index for row in rows], route_search.cell_mismatch(matrix, direction, must_have, reference))
            elif intensity > 0 and (with_score >= LIVE_MIN_CELLS or done >= len(new)):
                # The scale is the cells scored so far, so every cell scored so far is coloured again
                if done >= len(new) or time.perf_counter() - sent_at >= LIVE_RECOLOUR_S:
                    ids = list(scores)
                    values = colours(ids, route_search.cell_mismatch(np.array([scores[c] for c in ids]), direction, must_have))
                    sent_at, pending = time.perf_counter(), False
                else:
                    pending = True
            streamed = streamed or bool(values)
            emit({"type": "cells", "values": values, "done": done})

        rows = score_cache.predict(new, on_batch, _precomputed(request, new), cache=request.score_source != "live")
        for row, vector in zip(rows, _scores_matrix(rows)):      # the same rows again, in case the client does not report batches
            scores[row.h3_index] = vector

    def parse():
        result = preference_parser.get_preference(text)
        preference = result.preference
        emit({"type": "preference", "weights": [w.model_dump() for w in preference.weights if w.weight != 0],
              "must_have": list(preference.must_have), "intensity": round(route_search.split_preference(_vector(preference))[1], 3),
              "used_fallback": result.used_fallback})
        return result

    parsed = None
    if text:
        emit({"type": "start", "cells_total": len(prep.cells)})
        # The cells under the ellipse do not depend on the text, so the Model Service starts at once, in parallel with Gemini.
        with ThreadPoolExecutor(max_workers=2) as pool:
            parsing = pool.submit(copy_context().run, parse)
            predicting = pool.submit(copy_context().run, predict, prep.cell_ids(graph))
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
    if scored and (not streamed or pending) and result.intensity > 0:
        # Colours that were not sent while scoring (or not in their last state): every cell, on the final scale
        emit({"type": "cells", "values": colours([graph.cell_list[i] for i in prep.cells], result.mismatch), "done": len(scores)})
    lap("search")

    cared = [i for i in range(len(DIMENSION_NAMES)) if weights[i] != 0]

    def option(kind, candidate):
        values = route_search.profile(graph, prep.cells, X, candidate.edges, cared) if scored else {}
        return RouteOption(
            kind=kind, geometry=RouteGeometry(coordinates=graph.route_coords(candidate.nodes, candidate.edges)),
            distance_m=round(candidate.length_m, 1), detour=round(candidate.length_m / prep.base_length - 1, 4),
            match=round(candidate.match, 4), profile={DIMENSION_NAMES[i]: round(v, 4) for i, v in values.items()},
            conditions=graph.conditions(candidate.nodes, candidate.edges))

    routes = [option("shortest", result.shortest)] + [option(kind, c) for kind, c in result.options.items()]
    for r in routes[1:]:        # an option that another route (the shortest one included) beats on length and on match only offers other streets
        r.alternative = any(o is not r and o.distance_m <= r.distance_m and o.match >= r.match - route_search.MIN_GAIN for o in routes)
    chosen = next(r for r in routes if r.kind == result.recommended)
    kind_of = {id(c): kind for kind, c in result.options.items()} | {id(result.shortest): "shortest"}
    candidates = [RouteCandidate(detour=round(c.length_m / prep.base_length - 1, 4), match=round(c.match, 4), kind=kind_of.get(id(c)))
                  for c in result.candidates]
    base = reference if reference is not None else X[~np.isnan(X).any(axis=1)]          # the scale the colours used
    area_mean = {DIMENSION_NAMES[i]: round(float(base[:, i].mean()), 4) for i in cared} if len(base) else {}
    lap("response")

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
        cells_without_score=int(np.isnan(X).any(axis=1).sum()) if scored else 0, timings_ms=timings)


def plan_route(request: RouteRequest) -> RouteResponse:
    graph, prep = prepare(request)
    return _run(request, graph, prep, lambda event: None)


def error_status(exc: Exception) -> int:
    if isinstance(exc, model_client.ModelTimeoutError):
        return 504
    return 502 if isinstance(exc, model_client.ModelServiceError) else 500


def stream(request: RouteRequest, graph, prep):
    """Yield newline-delimited JSON events while the route is being planned.

    Events: start {cells_total}, preference {weights, must_have, intensity, used_fallback},
    cells {values: [[h3_index, match or null], ...], done} (match 0 = poor, 1 = good; one per finished batch, done = cells
    back so far; with a fixed scale the batch's own cells, with a live scale every cell scored so far, coloured again,
    or none while too few are back),
    then result {...RouteResponse} or error {status, detail}."""
    events: queue.Queue = queue.Queue()

    def work():
        try:
            events.put({"type": "result", **_run(request, graph, prep, events.put).model_dump()})
        except Exception as exc:  # reported to the client as an event because the HTTP status is already sent
            record_fields(error_type=type(exc).__name__, stream_status_code=error_status(exc))
            events.put({"type": "error", "status": error_status(exc), "detail": str(exc) or exc.__class__.__name__})
        finally:
            events.put(None)

    threading.Thread(target=copy_context().run, args=(work,), daemon=True).start()
    while (event := events.get()) is not None:
        yield json.dumps(event, separators=(",", ":")) + "\n"


def score_stream(request: RoutePlanRequest, graph, prep):
    """Score the cells of a pair of points before the rider has described the ride, so planning finds them ready.

    Events: start {cells_total}, progress {done, total} per finished batch, then done {cells_total} or error {status, detail}.
    The cells are the same ones stream() will need: the search area depends only on the two points."""
    events: queue.Queue = queue.Queue()
    cells = prep.cell_ids(graph)

    def work():
        done = [0]

        def on_batch(rows):
            done[0] += len(rows)
            events.put({"type": "progress", "done": done[0], "total": len(cells)})

        try:
            score_cache.predict(cells, on_batch, _precomputed(request, cells), cache=request.score_source != "live")
            events.put({"type": "done", "cells_total": len(cells)})
        except Exception as exc:
            record_fields(error_type=type(exc).__name__, stream_status_code=error_status(exc))
            events.put({"type": "error", "status": error_status(exc), "detail": str(exc) or exc.__class__.__name__})
        finally:
            events.put(None)

    yield json.dumps({"type": "start", "cells_total": len(cells)}, separators=(",", ":")) + "\n"
    threading.Thread(target=copy_context().run, args=(work,), daemon=True).start()
    while (event := events.get()) is not None:
        yield json.dumps(event, separators=(",", ":")) + "\n"
