"""POST /street-photos: the street photo nearest to each of up to MAX_PLACES places (Mapillary)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api import street_photos
from api.logging import record_fields

router = APIRouter(tags=["places"])
MAX_PLACES = 12


class Place(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class PhotoQuery(BaseModel):
    places: list[Place] = Field(max_length=MAX_PLACES)


class Photo(BaseModel):
    id: str
    thumb: str = Field(description="256 px wide")
    large: str = Field(description="1024 px wide")
    captured_at: int | None = Field(default=None, description="Milliseconds since 1970")
    distance_m: float
    link: str = Field(description="The photo on mapillary.com")


class Photos(BaseModel):
    photos: list[Photo | None] = Field(description="One per place asked, in order; null where there is no photo near it")


@router.post("/street-photos", response_model=Photos)
def photos(query: PhotoQuery):
    try:
        found = street_photos.find_all([(p.lat, p.lon) for p in query.places])
    except street_photos.PhotosUnavailable as error:
        raise HTTPException(503, str(error)) from error
    record_fields(places=len(query.places), photos=sum(p is not None for p in found))
    return {"photos": found}
