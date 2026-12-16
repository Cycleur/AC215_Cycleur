"""Outline of a whole-state region (prepare --network): the shape of its road cells, which the map draws instead of a box.
The app only accepts start and destination points inside it (src/frontend/src/lib/areas.mjs). Box regions have none."""
import h3
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import unary_union

RES = 8              # merge cells as their res-8 parents (about 0.7 km2), so the outline follows the roads to about 500 m
TOLERANCE = 0.003    # degrees, about 300 m. Widening before simplifying by the same amount keeps every parent inside.
DECIMALS = 4         # about 10 m


def outline(cells, res=RES, tolerance=TOLERANCE) -> dict:
    """GeoJSON MultiPolygon (lon, lat) around these H3 cells, with holes filled so a lake or roadless forest stays inside.
    Massachusetts comes out as one polygon of about 1,400 points."""
    parents = list({h3.cell_to_parent(h, res) for h in cells})
    assert parents, "no cells to draw an outline around"
    merged = shape(h3.cells_to_h3shape(parents).__geo_interface__)
    filled = unary_union([Polygon(p.exterior) for p in _parts(merged)]).buffer(tolerance).simplify(tolerance)
    polygons = sorted((Polygon(p.exterior) for p in _parts(filled)), key=lambda p: -p.area)
    return {"type": "MultiPolygon",
            "coordinates": [[[[round(x, DECIMALS), round(y, DECIMALS)] for x, y in p.exterior.coords]] for p in polygons]}


def _parts(geometry):
    return list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
