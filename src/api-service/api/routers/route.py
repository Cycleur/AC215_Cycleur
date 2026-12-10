from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse

from api import gpu_warm, model_client, refine, regions, road_graph, routing
from api.routing import RoutePlan, RoutePlanRequest, RouteRequest, RouteResponse
from api.logging import record_fields

router = APIRouter(tags=["routing"])


def error_status(exc: Exception) -> int:
    # Route calculation stays in the backend; the frontend only forwards requests.
    if isinstance(exc, road_graph.UnknownGraphError):
        return 404
    if isinstance(exc, road_graph.NoRouteError):
        return 422
    if isinstance(exc, regions.RegionLoadError):
        return 503
    if isinstance(exc, model_client.ModelTimeoutError):
        return 504
    return 502


def _error(exc: Exception) -> JSONResponse:
    """{"detail": a sentence the app can show}; a 422 also says why: code ("too_far_from_road", "not_connected",
    "outside_coverage", "no_loop" or "need_loop_length") and its details (which point, distance_m). See road_graph.NoRouteError."""
    body = {"detail": str(exc)}
    record_fields(error_type=type(exc).__name__)
    if isinstance(exc, road_graph.NoRouteError):
        body |= {"code": exc.code, **exc.info}
        record_fields(error_code=exc.code)
    return JSONResponse(body, status_code=error_status(exc))


def _start(request: RoutePlanRequest) -> None:
    record_fields(region=request.region_id, score_source=request.score_source, route_mode=request.route_mode)
    gpu_warm.touch()                # someone is using the app: warm GPUs stay on


_EXPECTED = (road_graph.UnknownGraphError, road_graph.NoRouteError, regions.RegionLoadError, model_client.ModelServiceError)


@router.post("/route/plan", response_model=RoutePlan)
def plan(request: RoutePlanRequest):
    """The shortest route and the cells that will be predicted. Instant; needs no text."""
    _start(request)
    try:
        result = routing.plan(request)
        record_fields(cell_count=len(result.cells), route_count=1)
        return result
    except _EXPECTED as exc:
        return _error(exc)


@router.post("/route/prescore")
def prescore(request: RoutePlanRequest):
    """Score the cells around a pair of points ahead of planning, reporting progress as newline-delimited JSON events."""
    _start(request)
    try:
        graph, prep = routing.prepare(request)
    except _EXPECTED as exc:
        return _error(exc)
    record_fields(cell_count=len(prep.cells))
    return StreamingResponse(routing.score_stream(request, graph, prep), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/route/stream")
def stream(request: RouteRequest):
    """Plan routes and report progress as newline-delimited JSON events (see routing.stream)."""
    _start(request)
    try:
        graph, prep = routing.prepare(request)      # unknown region and unreachable points are plain HTTP errors
    except _EXPECTED as exc:
        return _error(exc)
    return StreamingResponse(routing.stream(request, graph, prep), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/route/refine")
def refine_route(request: refine.RefineRequest):
    """A message after a route was chosen: a question (the app asks the advisor) or a change to the chosen route, reported as
    newline-delimited JSON events (see api/refine.py)."""
    _start(request)
    return StreamingResponse(refine.stream(request), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/route", response_model=RouteResponse)
def plan_route(request: RouteRequest):
    _start(request)
    try:
        return routing.plan_route(request)
    except _EXPECTED as exc:
        return _error(exc)
