"""POST /geocode: places matching a name, inside one region or several; POST /geocode/reverse: the name of a point tapped on
the map. POST, so what the rider types (and where they tap) is not written into access logs."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from api import geocode, road_graph
from api.logging import record_fields
from api.routing import Coordinate

router = APIRouter(tags=["places"])


class PlaceQuery(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    region_id: str = Field(max_length=100)    # where to look: no region is the default
    # Look in all of these instead (no point set yet and the map is not over any region); region_id is then one of them
    region_ids: list[Annotated[str, StringConstraints(max_length=100)]] | None = Field(default=None, min_length=1, max_length=10)
    near: Coordinate | None = None            # where the rider is looking: the places near it come first


class Place(BaseModel):
    name: str
    detail: str
    lat: float
    lon: float


class Places(BaseModel):
    places: list[Place]
    source: Literal["google", "tomtom"]     # the service that answered, for the credit under the list


@router.post("/geocode", response_model=Places)
def find(query: PlaceQuery):
    region_ids = tuple(sorted(set(query.region_ids or [query.region_id])))
    record_fields(region=",".join(region_ids))
    near = geocode.near_point(query.near.lat, query.near.lon) if query.near else None
    try:
        source, places = geocode.search(region_ids, " ".join(query.q.split()), near)
        record_fields(place_source=source)
        return {"places": list(places), "source": source}
    except road_graph.UnknownGraphError as error:
        raise HTTPException(404, str(error)) from error
    except geocode.PlaceSearchError as error:
        record_fields(error_type=type(error.__cause__).__name__)
        raise HTTPException(502, str(error)) from error


class PlaceName(BaseModel):
    name: str | None          # None: nothing named there (the map shows a dropped pin)
    detail: str = ""


@router.post("/geocode/reverse", response_model=PlaceName)
def name_here(point: Coordinate):
    return geocode.name_of(point.lat, point.lon) or {"name": None, "detail": ""}
