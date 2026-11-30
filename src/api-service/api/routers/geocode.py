"""POST /geocode: places matching a name, inside one region. POST, so what the rider types is not written into access logs."""
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from api import geocode, road_graph
from api.logging import record_fields
from api.schemas import DEFAULT_REGION

router = APIRouter(tags=["places"])


class PlaceQuery(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    region_id: str = Field(default=DEFAULT_REGION, max_length=100)


class Place(BaseModel):
    name: str
    detail: str
    lat: float
    lon: float


class Places(BaseModel):
    places: list[Place]


@router.post("/geocode", response_model=Places)
def find(query: PlaceQuery):
    record_fields(region=query.region_id)
    try:
        return {"places": list(geocode.search(query.region_id, " ".join(query.q.split())))}
    except road_graph.UnknownGraphError as error:
        raise HTTPException(404, str(error)) from error
    except geocode.PlaceSearchError as error:
        record_fields(error_type=type(error.__cause__).__name__)
        raise HTTPException(502, str(error)) from error
