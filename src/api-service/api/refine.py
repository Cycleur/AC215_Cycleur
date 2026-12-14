"""A message after a route was chosen (POST /route/refine): a question for the advisor, or a change to the chosen route.

One Gemini call (preference_parser.get_followup) says which it is. A question ends the reply there: the app sends it to the
advisor. A change is searched on the ride's own roads and scores (route_search.refine), from the chosen route, and answered
like a planned ride: the original route in the "shortest" slot (the app draws it grey and dashed), the small change as
"efficient" and the bigger change as "preferred".

Events (newline-delimited JSON): understood {intent, weights, must_have, intensity, length, unsupported, used_fallback};
for a change, then cells {values, done} (every cell coloured for the new wish) and result {...RefineResponse}; or error
{status, detail, code}.
"""
import time
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from api import preference_parser, regions, ride_scores, road_graph, route_search, routing, score_cache, sights, yardstick
from api.logging import record_fields
from api.routing import MIN_SCORED_SHARE, RouteGeometry, RoutePlanRequest, RouteResponse
from api.schemas import DIMENSION_NAMES, Preference


class RefineRequest(RoutePlanRequest):
    """The ride (its points, region, score source and limits, as when it was planned), the chosen route and the message."""
    text: str = Field(default="", max_length=2000)
    image: str | None = Field(default=None, max_length=preference_parser.IMAGE_MAX_CHARS)    # a photo with the message
    earlier_text: str = Field(default="", max_length=4000)     # what the route was planned for (and changed with) so far
    earlier: Preference = Field(default_factory=Preference)    # the wish the chosen route was found for
    route: RouteGeometry                                       # the chosen route, as the app received it
    ride_id: str | None = Field(default=None, max_length=128)  # the ride's live scores are kept under it (ride_scores.py)

    @field_validator("image")
    @classmethod
    def _a_photo(cls, value):
        if value is not None:
            preference_parser.read_image(value)
        return value

    @model_validator(mode="after")
    def _a_message(self):
        if not self.text.strip() and self.image is None:
            raise ValueError("Write a message or add a photo.")
        return self


class RefineInfo(BaseModel):
    """How the change went. reason: changed (at least one option), same_wish (the message asks for nothing new), unsupported
    (it only asks for what no dimension can do), nothing_better (no route nearby fits the new wish better), too_few_scores."""
    reason: Literal["changed", "same_wish", "unsupported", "nothing_better", "too_few_scores"]
    length: Literal["same", "longer", "shorter"]
    unsupported: list[str]
    original_m: float
    original_match: float = Field(ge=0, le=1, description="How well the original route fits the new wish")
    limit_m: float = Field(description="The longest a changed route could be")


class RefineResponse(RouteResponse):
    refine: RefineInfo


class ScoresExpired(Exception):
    """The ride's live scores are no longer kept (ride_scores.KEEP_S, or the API restarted): plan the ride again."""


def status_of(exc: Exception) -> tuple[int, dict]:
    """The HTTP status an error would have had, and its code (the app tells the rider what to do)."""
    if isinstance(exc, ScoresExpired):
        return 409, {"code": "scores_expired"}
    if isinstance(exc, road_graph.NoRouteError):
        return 422, {"code": exc.code, **exc.info}
    if isinstance(exc, road_graph.UnknownGraphError):
        return 404, {}
    if isinstance(exc, regions.RegionLoadError):
        return 503, {}
    if isinstance(exc, route_search.CannotRefine):
        return 422, {"code": "cannot_refine"}
    return routing.error_status(exc), {}


def _scores(request: RefineRequest, graph, prep) -> np.ndarray:
    """Raw scores of prep.cells: the ride's kept live scores, or the precomputed ones (score_cache)."""
    ids = prep.cell_ids(graph)
    if request.score_source == "live":
        X = ride_scores.get((request.ride_id, routing.prepare_key(request)), ids) if request.ride_id else None
        if X is None:
            raise ScoresExpired("This ride's satellite scores are no longer kept. Describe the ride again to change it.")
        return X
    rows = score_cache.predict(ids, None, routing._precomputed(request, ids))
    by_cell = dict(zip((r.h3_index for r in rows), routing._scores_matrix(rows)))
    return np.array([by_cell.get(c, np.full(len(DIMENSION_NAMES), np.nan)) for c in ids]).reshape(-1, len(DIMENSION_NAMES))


def _same(a: Preference, b: Preference) -> bool:
    weights = lambda p: {w.dimension: round(w.weight, 1) for w in p.weights if round(w.weight, 1) != 0}
    return weights(a) == weights(b) and set(a.must_have) == set(b.must_have)


def run(request: RefineRequest, emit) -> None:
    timings, last = {}, time.perf_counter()

    def lap(name):
        nonlocal last
        now = time.perf_counter()
        timings[name] = round((now - last) * 1000, 1)
        last = now

    parsed = (preference_parser.get_followup(request.text, request.earlier_text, request.earlier, image=request.image)
              if request.image else preference_parser.get_followup(request.text, request.earlier_text, request.earlier))
    followup = parsed.followup
    preference = followup.preference()
    weights = routing._vector(preference)
    direction, intensity = route_search.split_preference(weights)
    emit({"type": "understood", "intent": followup.intent, "weights": [w.model_dump() for w in followup.weights if w.weight != 0],
          "must_have": list(followup.must_have), "intensity": round(intensity, 3), "length": followup.length,
          "unsupported": list(followup.unsupported), "used_fallback": parsed.used_fallback})
    lap("understand")
    record_fields(refine_intent=followup.intent)
    if followup.intent == "question":
        return

    graph, prep = routing.prepare(request)
    lap("prepare")
    X = _scores(request, graph, prep)
    lap("scores")
    reference = yardstick.current()
    must_have = [DIMENSION_NAMES.index(name) for name in preference.must_have]
    scored_share = float((~np.isnan(X).any(axis=1)).mean()) if len(X) else 0.0
    same = _same(preference, request.earlier) and followup.length == "same"
    if same or scored_share < MIN_SCORED_SHARE:
        result = route_search.refine(graph, prep, X, weights, request.route.coordinates, must_have, reference,
                                     followup.length, tolls=())     # the original measured, nothing searched
        reason = "too_few_scores" if scored_share < MIN_SCORED_SHARE else "unsupported" if followup.unsupported else "same_wish"
    else:
        result = route_search.refine(graph, prep, X, weights, request.route.coordinates, must_have, reference, followup.length)
        reason = "changed" if result.options else "nothing_better"
    lap("search")
    if intensity > 0:
        emit({"type": "cells", "done": len(prep.cells), "values": [[graph.cell_list[i], None if np.isnan(m) else round(1 - float(m), 3)]
                                                                  for i, m in zip(prep.cells, result.mismatch)]})

    cared = [i for i in range(len(DIMENSION_NAMES)) if weights[i] != 0]
    edge_mis = None
    if intensity > 0:
        cell_mis = np.full(len(graph.cell_list), np.nan)
        cell_mis[prep.cells] = result.mismatch
        edge_mis = route_search.edge_mismatch(graph, cell_mis)
    original = result.original
    looks = sights.Sights(graph, prep.cells, X, weights, reference) if edge_mis is not None else None

    def option(kind, candidate):
        return routing.route_option(graph, prep, X, cared, edge_mis, kind, candidate, original.length_m, reference, looks)

    routes = [option("shortest", original)] + [option(kind, c) for kind, c in result.options.items()]
    chosen = next(r for r in routes if r.kind == result.recommended)
    kind_of = {id(c): kind for kind, c in result.options.items()} | {id(original): "shortest"}
    candidates = [routing.RouteCandidate(detour=round(c.length_m / original.length_m - 1, 4), match=round(c.match, 4), kind=kind_of.get(id(c)))
                  for c in result.candidates]
    lap("response")
    record_fields(refine_reason=reason, route_count=len(routes), timings_ms=timings)
    emit({"type": "result", **RefineResponse(
        region_id=request.region_id, geometry=chosen.geometry, distance_m=chosen.distance_m, routes=routes,
        recommended=result.recommended, weights=[w for w in preference.weights if w.weight != 0], must_have=list(preference.must_have),
        intensity=round(intensity, 3), used_fallback=parsed.used_fallback, candidates=candidates,
        max_detour=prep.max_detour, improved=bool(result.options), too_few_scores=reason == "too_few_scores",
        area_mean={DIMENSION_NAMES[i]: round(float(reference[:, i].mean()), 4) for i in cared},
        cells_scored=len(prep.cells), cells_without_score=int(np.isnan(X).any(axis=1).sum()), timings_ms=timings,
        refine=RefineInfo(reason=reason, length=followup.length, unsupported=list(followup.unsupported),
                          original_m=round(original.length_m, 1), original_match=round(original.match, 4),
                          limit_m=round(result.limit_m, 1)),
    ).model_dump()})


def stream(request: RefineRequest):
    return routing.ndjson(lambda emit: run(request, emit), status_of)

