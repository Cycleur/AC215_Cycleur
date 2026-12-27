"""Authenticated ride CRUD; the API is the only Firestore data-access layer."""
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from pydantic import BaseModel, ConfigDict, Field

from api.auth import delete_login, require_user
from api import ride_store

router = APIRouter(tags=["history"])


class VersionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    data: dict[str, Any]


class MessageWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    version_id: str = Field(min_length=1, max_length=128)
    order: int = Field(ge=0)
    lane: Literal["history", "messages", "route"]
    data: dict[str, Any]


class RideWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_revision: int = Field(ge=0)
    mutation_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    metadata: dict[str, Any] = Field(default_factory=dict)
    version: VersionWrite | None = None
    messages: list[MessageWrite] = Field(default_factory=list, max_length=100)


def call(operation, *args):
    try:
        return operation(*args)
    except (GoogleAPIError, GoogleAuthError, OSError) as error:
        raise HTTPException(503, "Ride history is unavailable. Check API Firestore ADC permissions and retry.") from error


@router.put("/users/me")
def sync_user(user=Depends(require_user)):
    return call(ride_store.sync_user, user)


@router.get("/rides")
def list_rides(limit: int = Query(20, ge=1, le=100), after: str | None = None, user=Depends(require_user)):
    return call(ride_store.list_rides, user["uid"], limit, after)


@router.put("/rides/{ride_id}")
def save_ride(ride_id: str, request: RideWrite, user=Depends(require_user)):
    return call(ride_store.save_ride, user["uid"], ride_id, request)


@router.get("/rides/{ride_id}")
def get_ride(ride_id: str, version_id: str | None = None, user=Depends(require_user)):
    return call(ride_store.get_ride, user["uid"], ride_id, version_id)


@router.get("/rides/{ride_id}/versions")
def versions(ride_id: str, user=Depends(require_user)):
    return call(ride_store.versions, user["uid"], ride_id)


@router.delete("/rides/{ride_id}")
def delete_ride(ride_id: str, user=Depends(require_user)):
    return call(ride_store.delete_ride, user["uid"], ride_id)


@router.delete("/rides")
def delete_all(user=Depends(require_user)):
    return call(ride_store.delete_all, user["uid"])


@router.delete("/users/me")
def delete_user(user=Depends(require_user)):
    # A guest has no way to sign in again: their token is the only proof there is, and all a new sign-in would give is another guest.
    guest = (user.get("firebase") or {}).get("sign_in_provider") == "anonymous"
    if not guest and time.time() - user.get("auth_time", 0) > 300:
        raise HTTPException(401, "Sign in again before deleting your account.")
    result = call(ride_store.delete_user, user["uid"])
    # Last, so a failure above leaves the rider a login to try again with
    return {**result, "login_deleted": delete_login(user["uid"])}
