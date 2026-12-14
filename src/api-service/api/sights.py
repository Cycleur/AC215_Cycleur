"""Which way to look from a place along a route: toward what the rider asked for (the water, the trees, old buildings).

The street photos of a route are taken where the roads fit the rider best (route_search.spots), but most were taken from a
car looking down the road, and what made the place fit (a river, a park) is beside it. Here the cells around a place say
where it is: each cell is valued by the rider's wishes (the dimensions they want, measured on the model's yardstick, as
scenery.py measures them), and the direction is the side where the cells are worth more than around them. The app opens
a 360-degree photo turned that way, and the photo search prefers one that can show it (street_photos.pick)."""
import math

import h3
import numpy as np

RINGS = 2              # rings of cells around the place (resolution 10: about 230 m)
MIN_CELLS = 6          # fewer scored cells around: no direction
MIN_SPREAD = 0.15      # the cells around differ by less than this (0..1 of the rider's wishes): nothing stands out
MIN_PULL = 0.25        # less than this share of the difference lies one way: it is all around, no one side
STRETCH = (2, 98)      # the yardstick's percentiles a score is measured between (as scenery.py)
METRES_PER_DEGREE = 111320.0


class Sights:
    """facing(lon, lat) -> degrees clockwise from north, or None. graph and cells: the cells that were scored (indices into
    graph.cell_list), X their raw scores (rows of cells; NaN where not scored), weights the rider's preference by
    dimension (only the wanted ones count), reference the model's yardstick."""

    def __init__(self, graph, cells, X, weights, reference):
        self._args = (graph, cells, X, weights, reference)
        self._value: dict[str, float] | None = None
        self._res = None

    def _values(self) -> dict[str, float]:
        if self._value is None:            # made once, when a place first asks: most answers have a few places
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
        values = self._values()
        if not values:
            return None
        here = h3.latlng_to_cell(lat, lon, self._res)
        kx = METRES_PER_DEGREE * math.cos(math.radians(lat))
        around = []                         # (value, unit east, unit north, weight): the road's own cell is left out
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
        return round(math.degrees(math.atan2(east, north)) % 360, 1)
