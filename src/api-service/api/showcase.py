"""Presentation mode (Help > Presentation mode): keep every service except the GPUs warm for a talk.
Turning it on warms the areas list, the tiles around the map centre and the knowledge base within that request, since the
API only has CPU while a request runs. The every-minute scheduler tick then keeps rag-service up until MAX_S.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from api import network, regions
from api.advisor.tools import rag
from api.logging import log_event

MAX_S = 3 * 3600                # off after this long
RAG_EVERY_S = 4 * 60            # Cloud Run lets an idle instance go after some minutes
RINGS = 2                       # tiles around the map centre, each about 3.5 km across
QUESTION = "Do cyclists have to use the bike lane when there is one?"     # any question reads the index

_lock = threading.Lock()
_state = {"on": False, "started": 0.0, "rag_at": 0.0, "warming": False, "steps": []}     # per process, so a restart turns it off


def _step(name: str, action) -> dict:
    """Run one warm-up and return {name, ok, ms, detail}. Failures are reported, not raised."""
    started = time.perf_counter()
    try:
        ok, detail = True, action()
    except Exception as exc:
        ok, detail = False, type(exc).__name__
        log_event("showcase_step_failed", "A presentation-mode warm-up failed", severity="WARNING", step=name, error_type=detail)
    return {"name": name, "ok": ok, "ms": round((time.perf_counter() - started) * 1000), "detail": detail}


def _areas() -> str:
    served = network.served()
    regions.list_regions(served)
    return f"{len(served)} areas"


def _around(region_id: str | None, lon: float | None, lat: float | None) -> str:
    net = network.of_region(region_id) if region_id else None
    if net is None or lon is None or lat is None:
        return "none: the map shows no area"
    return f"{net.warm(lon, lat, RINGS, regions.MODEL_RUN_ID)} tiles"


def _knowledge() -> str:
    rag._fetch(QUESTION)
    _state["rag_at"] = time.time()
    return "ready"


def turn_on(region_id: str | None = None, lon: float | None = None, lat: float | None = None) -> dict:
    """Warm everything in parallel and keep it warm for MAX_S. A second press while warming just returns the status."""
    with _lock:
        if _state["warming"]:
            return status()
        _state.update(on=True, started=time.time(), warming=True)
    try:
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(_step, "areas", _areas),
                    pool.submit(_step, "map", lambda: _around(region_id, lon, lat)),
                    pool.submit(_step, "knowledge", _knowledge)]
            steps = [job.result() for job in jobs]
    finally:
        _state["warming"] = False
    _state["steps"] = steps
    log_event("showcase_on", "Presentation mode on", region=region_id,
              steps={s["name"]: {"ok": s["ok"], "ms": s["ms"]} for s in steps})
    return status()


def turn_off() -> dict:
    if _state["on"]:
        log_event("showcase_off", "Presentation mode off", reason="turned off")
    _state.update(on=False, steps=[])
    return status()


def tick() -> None:
    """Called every minute. Turns off after MAX_S, otherwise asks the knowledge base again every RAG_EVERY_S."""
    if not _state["on"]:
        return
    now = time.time()
    if now - _state["started"] >= MAX_S:
        _state.update(on=False, steps=[])
        log_event("showcase_off", "Presentation mode off", reason="on for 3 h")
    elif now - _state["rag_at"] >= RAG_EVERY_S:
        _step("knowledge", _knowledge)


def status() -> dict:
    on = _state["on"]
    return {"on": on, "warming": _state["warming"], "steps": _state["steps"] if on else [],
            "off_in_s": max(0, round(_state["started"] + MAX_S - time.time())) if on else None}
