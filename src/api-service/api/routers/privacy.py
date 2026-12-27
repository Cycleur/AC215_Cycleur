"""Privacy & Data: the rider's analytics consent, and a copy of everything stored about them (api/privacy_store.py).
The owner always comes from the verified token; no request can name another rider. Deletion is DELETE /users/me (rides.py)."""
from typing import Literal

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from api import privacy_store
from api.auth import require_user
from api.routers.rides import call

router = APIRouter(prefix="/users/me", tags=["privacy"])
NO_STORE = {"Cache-Control": "no-store"}


class Consent(BaseModel):
    # forbid: research participation, a uid or an analytics ID in the body is an error, not ignored
    model_config = ConfigDict(extra="forbid")
    analytics: Literal["granted", "denied"]
    policy_version: str = Field(min_length=1, max_length=20)


@router.get("/privacy")
def get_privacy(response: Response, user=Depends(require_user)):
    response.headers.update(NO_STORE)
    return call(privacy_store.get_privacy, user["uid"])


@router.put("/privacy")
def set_privacy(request: Consent, response: Response, user=Depends(require_user)):
    response.headers.update(NO_STORE)
    return call(privacy_store.set_consent, user["uid"], request.analytics == "granted", request.policy_version)


@router.get("/export")
def export(user=Depends(require_user)):
    return StreamingResponse(call(privacy_store.export, user["uid"]), media_type="application/json",
                             headers={**NO_STORE, "Content-Disposition": 'attachment; filename="cycleur-my-data.json"'})
