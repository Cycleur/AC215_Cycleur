"""Warm GPUs for live demos (see api/gpu_warm.py): status, warm up and turn off (password), and the every-minute tick."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api import gpu_warm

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


@router.get("/gpu")
def gpu_status():
    return gpu_warm.status()


@router.post("/gpu/warm")
def gpu_warm_up(body: Password):
    return _call(gpu_warm.warm, body.password)


@router.post("/gpu/off")
def gpu_off(body: Password):
    return _call(gpu_warm.off, body.password)


@router.post("/gpu/tick")
def gpu_tick():
    return _call(gpu_warm.tick)
