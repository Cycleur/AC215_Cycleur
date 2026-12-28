"""Which way to turn a 360-degree street photo at a place along a route, toward what the rider asked for.
Most photos look down the road, while the river or park that made the place fit is beside it. The direction is the side
where the surrounding cells score higher on the rider's wishes, measured on the yardstick as in scenery.py."""
import math

import h3
import numpy as np

RINGS = 2              # rings of cells around the place, about 230 m at resolution 10
MIN_CELLS = 6          # fewer scored cells around give no direction
MIN_SPREAD = 0.15      # if values around differ by less than this, nothing stands out
MIN_PULL = 0.25        # below this share of the difference on one side, it is all around
STRETCH = (2, 98)      # yardstick percentiles, as in scenery.py
METRES_PER_DEGREE = 111320.0


class Sights:
    """Facing directions for the places of one answer.
    `cells` index graph.cell_list and X holds their raw scores, NaN where unscored. `weights` is the rider's preference
    per dimension, where only positive weights count, and `reference` is the model's yardstick."""

    def __init__(self, graph, cells, X, weights, reference):
        self._args = (graph, cells, X, weights, reference)
        self._value: dict[str, float] | None = None
        self._res = None

    def _values(self) -> dict[str, float]:
        if self._value is None:            # built on first use, then shared by the few places of an answer
            graph, cells, X, weights, reference = self._args
            self._value = {}
            wants = np.clip(np.asarray(weights, dtype=float), 0, None)
            if X is None or not len(X) or reference is None or not len(reference) or wants.sum() <= 0:
                return self._value
            lo, hi = np.percentile(reference, STRETCH, axis=0)
            span = np.where(hi - lo > 1e-9, hi - lo, np.inf)
            scaled = np.clip((np.asarray(X, dtype=float) - lo) / span, 0, 1)
            known = ~np.isnan(scaled).any(axis=1)
            value = np.nan_to_num(scaled) @ wants / wants.sum()
            ids = graph.cell_list
            self._value = {ids[c]: float(v) for c, v, k in zip(cells, value, known) if k}
            if self._value:
                self._res = h3.get_resolution(next(iter(self._value)))
        return self._value

    def facing(self, lon: float, lat: float) -> float | None:
        """Degrees clockwise from north toward the better side, or None if no side stands out."""
        values = self._values()
        if not values:
            return None
        here = h3.latlng_to_cell(lat, lon, self._res)
        kx = METRES_PER_DEGREE * math.cos(math.radians(lat))
        around = []                         # (value, unit east, unit north, weight); the road's own cell is skipped
        for ring in range(1, RINGS + 1):
            for cell in h3.grid_ring(here, ring):
                v = values.get(cell)
                if v is None:
                    continue
                clat, clon = h3.cell_to_latlng(cell)
                dx, dy = (clon - lon) * kx, (clat - lat) * METRES_PER_DEGREE
                d = math.hypot(dx, dy) or 1.0
                around.append((v, dx / d, dy / d, 1.0 / ring))          # the nearer ring counts more
        if len(around) < MIN_CELLS:
            return None
        vs = [a[0] for a in around]
        if max(vs) - min(vs) < MIN_SPREAD:
            return None
        weight = sum(a[3] for a in around)
        mean = sum(a[0] * a[3] for a in around) / weight
        east = sum((a[0] - mean) * a[1] * a[3] for a in around)
        north = sum((a[0] - mean) * a[2] * a[3] for a in around)
        total = sum(abs(a[0] - mean) * a[3] for a in around)
        if total <= 0 or math.hypot(east, north) / total < MIN_PULL:
            return None
        return round(math.degrees(math.atan2(east, north)), 1) % 360      # rounded first: 359.97 is north again, not 360
