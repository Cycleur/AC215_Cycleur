"""The areas the app serves (regions.py reads them)."""
from fastapi import APIRouter, HTTPException

from api import regions

router = APIRouter()


@router.get("/regions")
def get_regions() -> dict:
    """The areas the app serves: region_id, name, bbox [west, south, east, north], timezone."""
    try:
        return {"regions": regions.list_regions()}
    except regions.RegionLoadError as exc:
        raise HTTPException(503, str(exc)) from exc

