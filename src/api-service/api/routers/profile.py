"""The rider's profile picture: read it, replace it, remove it (api/avatar_store.py)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from api import avatar_store
from api.auth import require_user
from api.routers.rides import call

router = APIRouter(prefix="/users/me/avatar", tags=["profile"])


class Picture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image: str = Field(min_length=1, max_length=avatar_store.MAX_CHARS)


@router.get("")
def get_avatar(user=Depends(require_user)):
    return call(avatar_store.get_avatar, user["uid"])


@router.put("")
def set_avatar(request: Picture, user=Depends(require_user)):
    return call(avatar_store.set_avatar, user["uid"], request.image)


@router.delete("")
def remove_avatar(user=Depends(require_user)):
    return call(avatar_store.remove_avatar, user["uid"])
