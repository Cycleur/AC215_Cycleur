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


@router.get("/regions/{region_id}")
def get_region(region_id: str) -> dict:
    """The H3 cells of one region (the deployment check uses it)."""
    try:
        return {"region_id": region_id, "h3_index": list(regions.cells(region_id))}
    except regions.UnknownRegionError as exc:
        raise HTTPException(404, str(exc)) from exc
    except regions.RegionLoadError as exc:
        raise HTTPException(503, str(exc)) from exc
