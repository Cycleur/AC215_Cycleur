"""The rider's remembered habits: read them, keep what an answer proposed, delete them."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from api import memory_store
from api.auth import require_user
from api.routers.rides import call

router = APIRouter(prefix="/users/me/memories", tags=["memory"])


class Remember(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ride_id: str = Field(min_length=1, max_length=128)


@router.get("")
def list_memories(user=Depends(require_user)):
    return call(memory_store.list_memories, user["uid"])


@router.put("/{turn_id}")
def remember(turn_id: str, request: Remember, user=Depends(require_user)):
    return call(memory_store.remember, user["uid"], request.ride_id, turn_id)


@router.delete("/{memory_id}")
def forget(memory_id: str, user=Depends(require_user)):
    return call(memory_store.forget, user["uid"], memory_id)


@router.delete("")
def forget_all(user=Depends(require_user)):
    return call(memory_store.forget_all, user["uid"])
