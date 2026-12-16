"""The routing regression cases (cases.json) and the route_search inputs for each.

build() prepares a case the way the API handles a request with precomputed scores, so a search algorithm can be
developed and checked without the API, Gemini or the Model Service:

    # REGIONS_ROOT=tests/data/regions (the Boston test region, in git), from src/api-service
    from api import route_search
    from regression.cases import build, load_cases

    case = build(load_cases("city_ma_boston_big")[0])
    result = route_search.search(case.graph, case.prep, case.X, case.weights, case.must_have, case.reference,
                                 add_alternatives=True)

REGIONS_ROOT must be set before api is imported, since api.regions reads it once.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from api import network, regions, road_graph, route_search, routing, yardstick
from api.schemas import DIMENSION_NAMES

FILE = Path(__file__).with_name("cases.json")
_DATA = json.loads(FILE.read_text(encoding="utf-8"))
PREFERENCES: dict[str, dict] = _DATA["preferences"]      # name -> {text, weights}
LIMITS: dict = _DATA["limits"]                           # the app's default search area: max_detour, max_extra_m


@dataclass(frozen=True)
class Case:
    name: str
    region: str
    origin: tuple[float, float]           # (lat, lon)
    destination: tuple[float, float]
    preference: str                       # a key of PREFERENCES
    tags: tuple[str, ...] = ()
    expect_status: int | None = None      # the HTTP error the API must answer with; None means routes
    note: str = ""
    expect_code: str | None = None        # which error: too_far_from_road, not_connected, outside_coverage
    max_detour: float = LIMITS["max_detour"]      # the search area, as the app sends it (RoutePlanRequest)
    max_extra_m: float = LIMITS["max_extra_m"]

    @property
    def key(self) -> str:
        return f"{self.region}/{self.name}"


@dataclass
class Built:
    """Everything route_search.search takes for one case."""
    case: Case
    graph: road_graph.Graph
    prep: route_search.Prepared
    X: np.ndarray                         # raw scores of prep.cells, DIMENSION_NAMES order (NaN row: no score)
    reference: np.ndarray | None          # the model's yardstick (api/yardstick.py): what "good" and "poor" are measured against
    weights: np.ndarray                   # one per dimension, -1..1
    must_have: list[int] = field(default_factory=list)


def load_cases(region: str | None = None, names=None) -> list[Case]:
    """The cases, optionally of one region and with the given names only."""
    out = []
    for c in _DATA["cases"]:
        limits = {**LIMITS, **c.get("limits", {})}
        case = Case(c["name"], c["region"], tuple(c["origin"]), tuple(c["destination"]), c["preference"],
                    tuple(c.get("tags", ())), c.get("expect_status"), c.get("note", ""), expect_code=c.get("expect_code"),
                    max_detour=limits["max_detour"], max_extra_m=limits["max_extra_m"])
        if (region is None or case.region == region) and (not names or case.name in names):
            out.append(case)
    return out


def weights(preference: str) -> np.ndarray:
    w = PREFERENCES[preference]["weights"]
    return np.array([float(w.get(name, 0.0)) for name in DIMENSION_NAMES])


def must_have(preference: str) -> list[int]:
    return [DIMENSION_NAMES.index(name) for name in PREFERENCES[preference].get("must_have", [])]


def scores_for(region: str, cell_ids: list[str]) -> np.ndarray:
    """The precomputed raw scores of these cells, from the region's network (NaN rows for cells without one)."""
    X = np.full((len(cell_ids), len(DIMENSION_NAMES)), np.nan)
    index = {cell: i for i, cell in enumerate(cell_ids)}
    for score in network.serving(region).precomputed(regions.MODEL_RUN_ID, cell_ids):
        X[index[score.h3_index]] = [score.scores[name] for name in DIMENSION_NAMES]
    return X


def build(case: Case, preference: str | None = None, max_detour: float | None = None, max_extra_m: float | None = None) -> Built:
    """The route_search.search inputs for a case; raises NoRouteError (the API's 422) as the API does.
    `preference` (a key of PREFERENCES), `max_detour` and `max_extra_m` override the case's own."""
    preference = preference or case.preference
    max_detour = case.max_detour if max_detour is None else max_detour
    max_extra_m = case.max_extra_m if max_extra_m is None else max_extra_m
    (o_lat, o_lon), (d_lat, d_lon) = case.origin, case.destination
    graph = routing.graph_for(case.region, (o_lon, o_lat), (d_lon, d_lat), max_detour, max_extra_m)
    prep = route_search.prepare(graph, (o_lon, o_lat), (d_lon, d_lat), max_detour, max_extra_m)
    return Built(case, graph, prep, scores_for(case.region, prep.cell_ids(graph)), yardstick.current(),
                 weights(preference), must_have(preference))
