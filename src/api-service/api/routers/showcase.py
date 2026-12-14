"""Presentation mode (see api/showcase.py): status, on (warms every service but the GPUs, for 3 h), off."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from api import showcase

router = APIRouter(tags=["showcase"])


class Area(BaseModel):
    """The middle of the map and the area there (none: the map shows no area), whose roads and scores are warmed."""
    region_id: str | None = Field(default=None, max_length=100)
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)


@router.get("/showcase")
def showcase_status():
    return showcase.status()


@router.post("/showcase/on")
def showcase_on(area: Area):
    return showcase.turn_on(area.region_id, area.lon, area.lat)


@router.post("/showcase/off")
def showcase_off():
    return showcase.turn_off()
