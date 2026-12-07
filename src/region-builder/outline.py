"""
The outline of a region on the map: the shape of where its road cells are, for a whole state (prepare --network) instead of
the box around it. The app draws it, and only takes start and destination points inside it (src/frontend/src/lib/areas.mjs).
Written to gs://<bucket>/regions/<region>/outline.json; a region made from a box has none and is drawn as its box.
"""
import h3
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import unary_union

RES = 8              # the cells are merged as their resolution-8 parents (about 0.7 km2 each): the outline follows the roads to about 500 m
TOLERANCE = 0.003    # degrees (about 300 m): the shape is widened by this much, then simplified by as much, so it still holds every parent
DECIMALS = 4         # about 10 m


def outline(cells, res=RES, tolerance=TOLERANCE) -> dict:
    """A GeoJSON MultiPolygon (lon, lat) around these H3 cells: their parents at res merged, holes filled (a lake or a forest
    without roads stays inside), widened and simplified by tolerance. Massachusetts: one polygon of about 1,400 points."""
    parents = list({h3.cell_to_parent(h, res) for h in cells})
    assert parents, "no cells to draw an outline around"
    merged = shape(h3.cells_to_h3shape(parents).__geo_interface__)
    filled = unary_union([Polygon(p.exterior) for p in _parts(merged)]).buffer(tolerance).simplify(tolerance)
    polygons = sorted((Polygon(p.exterior) for p in _parts(filled)), key=lambda p: -p.area)
    return {"type": "MultiPolygon",
            "coordinates": [[[[round(x, DECIMALS), round(y, DECIMALS)] for x, y in p.exterior.coords]] for p in polygons]}


def _parts(geometry):
    return list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
