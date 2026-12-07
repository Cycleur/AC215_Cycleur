import h3
from shapely.geometry import Point, shape

import outline


def disk(lat, lon, rings):
    """The resolution-10 cells around a point, as a region's road cells"""
    return h3.grid_disk(h3.latlng_to_cell(lat, lon, 10), rings)


def test_the_outline_holds_every_cell_and_fills_the_holes_between_them():
    ring = set(disk(42.30, -71.80, 60)) - set(disk(42.30, -71.80, 40))      # a ring of road cells around a lake without roads
    g = outline.outline(ring)
    poly = shape(g)
    assert g["type"] == "MultiPolygon" and len(g["coordinates"]) == 1 and len(g["coordinates"][0]) == 1   # one polygon, no hole
    assert all(poly.contains(Point(lon, lat)) for lat, lon in map(h3.cell_to_latlng, ring))
    assert poly.contains(Point(-71.80, 42.30))                                     # the lake
    assert not poly.contains(Point(-71.65, 42.30))                                 # 12 km away (the ring reaches 7-8)
    assert all(len(f"{x}".split(".")[-1]) <= outline.DECIMALS for p in g["coordinates"] for x, _ in p[0])


def test_areas_far_apart_are_separate_polygons_the_largest_first():
    g = outline.outline(set(disk(42.30, -71.80, 10)) | set(disk(42.40, -71.20, 30)))
    assert len(g["coordinates"]) == 2
    assert shape({"type": "Polygon", "coordinates": g["coordinates"][0]}).contains(Point(-71.20, 42.40))
