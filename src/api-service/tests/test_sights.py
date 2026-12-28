"""Which way to look from a spot: toward the cells the rider's wishes value most around it."""
from types import SimpleNamespace

import h3
import numpy as np

from api.schemas import DIMENSION_NAMES
from api.sights import Sights

LAT, LON = 42.3601, -71.0942
WATER = DIMENSION_NAMES.index("water_access")
REFERENCE = np.repeat(np.linspace(0, 1, 101)[:, None], len(DIMENSION_NAMES), axis=1)


def around(value_of):
    """The cells of three rings round the spot, each scored by value_of(cell) on water (all else 0.5)."""
    here = h3.latlng_to_cell(LAT, LON, 10)
    cells = list(h3.grid_disk(here, 3))
    X = np.full((len(cells), len(DIMENSION_NAMES)), 0.5)
    X[:, WATER] = [value_of(c) for c in cells]
    return SimpleNamespace(cell_list=cells), np.arange(len(cells)), X


def wants_water():
    w = np.zeros(len(DIMENSION_NAMES))
    w[WATER] = 1.0
    return w


def test_it_looks_toward_the_water():
    graph, cells, X = around(lambda c: 0.9 if h3.cell_to_latlng(c)[1] > LON + 0.0003 else 0.1)       # water to the east
    facing = Sights(graph, cells, X, wants_water(), REFERENCE).facing(LON, LAT)
    assert facing is not None and abs(facing - 90) < 25


def test_north_is_0_and_never_360():
    """359.97 rounds to 360, which the API refuses."""
    for tilt in np.linspace(-0.0001, 0.0001, 41):
        graph, cells, X = around(lambda c: 0.5 + (h3.cell_to_latlng(c)[0] - LAT) * 50 + (h3.cell_to_latlng(c)[1] - LON) * tilt * 1e4)
        assert 0 <= Sights(graph, cells, X, wants_water(), REFERENCE).facing(LON, LAT) < 360


def test_no_direction_when_nothing_stands_out_or_nothing_is_wanted():
    graph, cells, X = around(lambda c: 0.6)
    assert Sights(graph, cells, X, wants_water(), REFERENCE).facing(LON, LAT) is None              # the same all round
    graph, cells, X = around(lambda c: 0.9 if h3.cell_to_latlng(c)[1] > LON else 0.1)
    avoid = -wants_water()
    assert Sights(graph, cells, X, avoid, REFERENCE).facing(LON, LAT) is None                      # only avoided
    assert Sights(graph, cells, None, wants_water(), REFERENCE).facing(LON, LAT) is None           # not scored
    assert Sights(graph, cells, X, wants_water(), REFERENCE).facing(LON + 1, LAT) is None          # far from the cells
