"""Warm GPUs for live demos (api/gpu_warm.py): status, password-protected warm-up and shutdown, and the per-minute tick,
which also keeps presentation mode going (api/showcase.py)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api import gpu_warm, showcase
from api.auth import require_user

router = APIRouter(tags=["gpu"])


class Password(BaseModel):
    password: str = Field(max_length=100)


def _call(action, *args):
    try:
        return action(*args)
    except gpu_warm.WarmError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except Exception as exc:        # Cloud Run refused or could not be reached
        raise HTTPException(502, "Could not change the Model Service on Cloud Run") from exc


@router.get("/gpu", dependencies=[Depends(require_user)])
def gpu_status():
    return gpu_warm.status()


@router.post("/gpu/warm", dependencies=[Depends(require_user)])
def gpu_warm_up(body: Password):
    return _call(gpu_warm.warm, body.password)


@router.post("/gpu/off", dependencies=[Depends(require_user)])
def gpu_off(body: Password):
    return _call(gpu_warm.off, body.password)


@router.post("/gpu/tick")
def gpu_tick():
    showcase.tick()                 # presentation mode: keeps the knowledge base warm, ends after 3 h
    return _call(gpu_warm.tick)
