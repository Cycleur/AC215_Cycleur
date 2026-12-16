"""Re-measure how well each route fits its preference with one fixed yardstick, so two runs compare fairly.

A snapshot's own `match` depends on the baseline and code of its run, so a change there moves the numbers even for the
same street. Here every route is scored the same way: a point every 20 m, the H3 cell (resolution 10) under each, the
region's precomputed scores, and mismatch against the model's yardstick (api/yardstick.py) as in the app. Match is 1
minus the mean over the points, and unscored cells count as neutral, as in the search.

Needs REGIONS_ROOT or the bucket for the scores; the preference comes from cases.json by the row's name.
"""
import h3
import numpy as np

from api import route_search
from api import yardstick as model_yardstick
from api.road_graph import metres_per_degree
from regression.cases import PREFERENCES, must_have, scores_for, weights
from regression.run import route_coords

STEP_M = 20.0
TIERS = (0.2, 0.5, 1.0)           # detour budgets the runs are compared at: the best route at most this much longer


def _cells_along(coords) -> list[str]:
    xy = np.asarray(coords, dtype=float)                       # (lon, lat)
    kx, ky = metres_per_degree(float(xy[:, 1].mean()))
    cells = []
    for (lon0, lat0), (lon1, lat1) in zip(xy[:-1], xy[1:]):
        n = max(1, int(np.hypot((lon1 - lon0) * kx, (lat1 - lat0) * ky) // STEP_M))
        for t in (np.arange(n) + 0.5) / n:                     # one point per STEP_M, in the middle of each piece
            cells.append(h3.latlng_to_cell(lat0 + t * (lat1 - lat0), lon0 + t * (lon1 - lon0), 10))
    return cells


def fixed_matches(row: dict) -> list[float] | None:
    """The match of each route of a snapshot row (shortest first) by the fixed yardstick; None without geometry."""
    if row.get("status") != "ok" or any(route_coords(r) is None for r in row["routes"]) or row["preference"] not in PREFERENCES:
        return None
    direction, intensity = route_search.split_preference(weights(row["preference"]))
    reference = model_yardstick.current()
    out = []
    for route in row["routes"]:
        cells = _cells_along(route_coords(route))
        unique = sorted(set(cells))
        X = scores_for(row["region"], unique)
        mis = route_search.cell_mismatch(X, direction, must_have(row["preference"]), reference) if intensity > 0 \
            else np.zeros(len(unique))
        by_cell = dict(zip(unique, np.where(np.isnan(mis), route_search.MISSING_MISMATCH, mis)))
        out.append(float(1 - np.mean([by_cell[c] for c in cells])) if cells else 0.0)
    return out


def best_within(row: dict, matches: list[float], tier: float) -> float:
    """The best fixed match among the routes at most `tier` longer than the shortest (the shortest always counts)."""
    return max(m for r, m in zip(row["routes"], matches) if r["detour"] <= tier + 1e-4)
