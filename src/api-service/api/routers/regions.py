"""The areas the app serves: the regions the road networks list (network.py), described by their region.json (regions.py)."""
from fastapi import APIRouter, HTTPException

from api import network, regions

router = APIRouter()


@router.get("/regions")
def get_regions() -> dict:
    """The areas the app serves: region_id, name, bbox [west, south, east, north], timezone, and outline (a GeoJSON
    MultiPolygon of a whole state's shape, or null: the area is its box)."""
    try:
        return {"regions": regions.list_regions(network.served())}
    except regions.RegionLoadError as exc:
        raise HTTPException(503, str(exc)) from exc
