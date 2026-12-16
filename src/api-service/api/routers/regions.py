"""The areas the app serves: the regions the road networks list (network.py), described by their region.json (regions.py)."""
from fastapi import APIRouter, HTTPException

from api import network, regions

router = APIRouter()


@router.get("/regions")
def get_regions() -> dict:
    """Served areas with region_id, name, bbox [west, south, east, north], timezone and outline. The outline is a
    GeoJSON MultiPolygon of a whole state, or null when the box is the area."""
    try:
        return {"regions": regions.list_regions(network.served())}
    except regions.RegionLoadError as exc:
        raise HTTPException(503, str(exc)) from exc
