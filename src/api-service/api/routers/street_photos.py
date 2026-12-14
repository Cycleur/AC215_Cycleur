"""POST /street-photos: the street photo nearest to each of up to MAX_PLACES places (Mapillary).
GET /street-photos/{image_id}/sequence: the photos taken just before and after one, to step along the street."""
from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from api import street_photos
from api.logging import record_fields

router = APIRouter(tags=["places"])
MAX_PLACES = 12
MAX_AROUND = 30


class Place(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    facing: float | None = Field(default=None, ge=0, lt=360, description="The route spot's facing: a photo that can show it is preferred")


class PhotoQuery(BaseModel):
    places: list[Place] = Field(max_length=MAX_PLACES)


class Photo(BaseModel):
    id: str
    thumb: str = Field(description="256 px wide")
    large: str = Field(description="1024 px wide")
    captured_at: int | None = Field(default=None, description="Milliseconds since 1970")
    distance_m: float
    link: str = Field(description="The photo on mapillary.com")
    is_pano: bool = Field(default=False, description="A 360-degree panorama (preferred where there is one about as near)")
    pano: str | None = Field(default=None, description="A panorama's whole picture to turn around in, 2048 px wide")
    compass: float | None = Field(default=None, description="Degrees clockwise from north the middle of the photo faces")


class Photos(BaseModel):
    photos: list[Photo | None] = Field(description="One per place asked, in order; null where there is no photo near it")


@router.post("/street-photos", response_model=Photos)
def photos(query: PhotoQuery):
    try:
        found = street_photos.find_all([(p.lat, p.lon, p.facing) for p in query.places])
    except street_photos.PhotosUnavailable as error:
        raise HTTPException(503, str(error)) from error
    record_fields(places=len(query.places), photos=sum(p is not None for p in found))
    return {"photos": found}


class SequencePhoto(BaseModel):
    id: str
    at: int = Field(description="Its place in the whole sequence, from 0")
    lat: float
    lon: float
    compass: float | None = Field(default=None, description="Degrees clockwise from north the camera faced")
    captured_at: int | None = Field(default=None, description="Milliseconds since 1970")
    is_pano: bool = Field(description="A 360-degree panorama")
    thumb: str = Field(description="256 px wide")
    large: str = Field(description="1024 px wide")
    pano: str | None = Field(default=None, description="A panorama's whole picture to turn around in, 2048 px wide")
    creator: str | None = Field(default=None, description="Who took it (Mapillary user name)")
    link: str = Field(description="The photo on mapillary.com")


class Sequence(BaseModel):
    sequence_id: str
    total: int = Field(description="Photos in the whole sequence")
    start: int = Field(description="Place in the whole sequence of the first photo here")
    index: int = Field(description="Where the photo asked for is in images")
    images: list[SequencePhoto] = Field(description="In the order they were taken; photos Mapillary could not give are left "
                                                    "out (see at)")


@router.get("/street-photos/{image_id}/sequence", response_model=Sequence)
def sequence(image_id: str = Path(pattern=r"^[0-9]{1,20}$", description="A Mapillary image id"),
             around: int = Query(12, ge=1, le=MAX_AROUND, description="Photos to give on each side")):
    try:
        found = street_photos.sequence(image_id, around)
    except street_photos.PhotoNotFound as error:
        raise HTTPException(404, str(error)) from error
    except street_photos.PhotosUnavailable as error:
        raise HTTPException(503, str(error)) from error
    record_fields(photos=len(found["images"]))
    return found
