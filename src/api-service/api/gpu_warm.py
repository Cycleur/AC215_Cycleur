"""Warm GPUs for live demos.

Warming sets the Model Service's Cloud Run minimum to WARM_INSTANCES, so live scores are computed by all its GPUs at once.
Without it a live request mostly gets the one instance that happens to be up: a new GPU instance needs about 40 s, longer
than the request. The minimum goes back to 0 after IDLE_S without a route request (anyone's), and after MAX_S in any case.
Warming and turning off need GPU_WARM_PASSWORD (set from .env when the API is deployed).

A Cloud Scheduler job calls /gpu/tick every minute (src/deployment/README.md), so the GPUs are turned off even when nobody
has the page open. The state is kept in this process: the API runs as a single instance, so every route request and every
tick reach it. A restarted process knows of no warm-up, so its next tick turns the GPUs off: losing the state can cost a
warm-up, never money. For the same reason a minimum set by hand (gcloud, console) is also set back to 0 by the next tick.
"""
import hmac
import os
import threading
import time

import google.auth
from google.auth.transport.requests import AuthorizedSession

from api.logging import log_event

WARM_INSTANCES = 6              # the Model Service's maximum (our L4 GPU quota)
IDLE_S = 5 * 60                 # off after this long without a route request
MAX_S = 2 * 3600                # off after this long whatever happens
STARTUP_S = 60                  # about how long new GPU instances take to be ready
MAX_FAILURES, LOCK_S = 5, 10 * 60   # wrong passwords in a row before warming is refused for LOCK_S
MODEL_SERVICE = "projects/{project}/locations/us-east4/services/greenpath-model-service"

_lock = threading.Lock()
_state = {"on": False, "started": 0.0, "active": 0.0, "failures": 0, "locked_until": 0.0}


class WarmError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


# ---------- the Model Service's minimum on Cloud Run ----------

def _url() -> str:
    return "https://run.googleapis.com/v2/" + MODEL_SERVICE.format(project=os.environ["GCP_PROJECT"])


def _session() -> AuthorizedSession:
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(credentials)


def get_min() -> int:
    response = _session().get(_url(), timeout=30)
    response.raise_for_status()
    return int(response.json().get("scaling", {}).get("minInstanceCount", 0))


def set_min(count: int) -> None:
    """Change only the service-level minimum: no new revision, the maximum stays as it is."""
    session = _session()
    service = session.get(_url(), timeout=30)
    service.raise_for_status()
    scaling = {**service.json().get("scaling", {}), "minInstanceCount": count}
    session.patch(_url(), params={"updateMask": "scaling"}, json={"scaling": scaling}, timeout=60).raise_for_status()


# ---------- warming, activity, turning off ----------

def _check(password: str) -> None:
    expected = os.getenv("GPU_WARM_PASSWORD")
    if not expected:
        raise WarmError(503, "GPU warm-up is not set up on this server")
    now = time.time()
    with _lock:
        if now < _state["locked_until"]:
            raise WarmError(429, f"Too many wrong passwords. Try again in {int((_state['locked_until'] - now) // 60) + 1} min.")
        if not hmac.compare_digest(password.encode(), expected.encode()):
            _state["failures"] += 1
            if _state["failures"] >= MAX_FAILURES:
                _state.update(failures=0, locked_until=now + LOCK_S)
            raise WarmError(403, "Wrong password")
        _state["failures"] = 0


def touch() -> None:
    """A route request: the warm GPUs stay on for IDLE_S more."""
    if _state["on"]:
        _state["active"] = time.time()


def warm(password: str) -> dict:
    _check(password)
    now = time.time()
    with _lock:
        _state.update(on=True, started=now, active=now)     # first, so a tick in between does not turn them off
    try:
        set_min(WARM_INSTANCES)
    except Exception:
        _state["on"] = False
        raise
    log_event("gpu_warm", "GPUs warmed", instances=WARM_INSTANCES)
    return status()


def _turn_off(reason: str) -> None:
    _state["on"] = False
    set_min(0)
    log_event("gpu_off", "GPUs back to 0 when idle", reason=reason)


def off(password: str) -> dict:
    _check(password)
    _turn_off("turned off")
    return status()


def tick() -> dict:
    """Every minute (Cloud Scheduler): turn the GPUs off when idle for IDLE_S, on for MAX_S, or not warmed here."""
    now = time.time()
    on, idle, long = _state["on"], now - _state["active"] >= IDLE_S, now - _state["started"] >= MAX_S
    if on and not (idle or long):
        return status()
    current = get_min()
    if current > 0:
        _turn_off("no route request for 5 min" if on and idle else "on for 2 h" if on else "not warmed by this API process")
    else:
        _state["on"] = False         # already at 0 (e.g. a model deploy): nothing to keep
    return status()


def status() -> dict:
    """What the page shows. Reads the live minimum from Cloud Run (None if it cannot)."""
    now = time.time()
    try:
        current = get_min()
    except Exception:
        current = None
    on = _state["on"]
    off_at = min(_state["active"] + IDLE_S, _state["started"] + MAX_S)
    return {"configured": bool(os.getenv("GPU_WARM_PASSWORD")), "on": on, "gpus": WARM_INSTANCES, "min_instances": current,
            "starting": on and now - _state["started"] < STARTUP_S, "idle_limit_s": IDLE_S,
            "off_in_s": max(0, round(off_at - now)) if on else None}
