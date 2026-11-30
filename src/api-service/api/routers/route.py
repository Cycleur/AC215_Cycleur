from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from api import gpu_warm, model_client, regions, road_graph, routing
from api.routing import RoutePlan, RoutePlanRequest, RouteRequest, RouteResponse
from api.logging import record_fields

router = APIRouter(tags=["routing"])


def _http_error(exc: Exception) -> HTTPException:
    # Route calculation stays in the backend; the frontend only forwards requests.
    if isinstance(exc, road_graph.UnknownGraphError):
        return HTTPException(404, str(exc))
    if isinstance(exc, road_graph.NoRouteError):
        return HTTPException(422, str(exc))
    if isinstance(exc, regions.RegionLoadError):
        return HTTPException(503, str(exc))
    if isinstance(exc, model_client.ModelTimeoutError):
        return HTTPException(504, str(exc))
    return HTTPException(502, str(exc))


def _start(request: RoutePlanRequest) -> None:
    record_fields(region=request.region_id, score_source=request.score_source)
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
        raise _http_error(exc) from exc


@router.post("/route/prescore")
def prescore(request: RoutePlanRequest):
    """Score the cells around a pair of points ahead of planning, reporting progress as newline-delimited JSON events."""
    _start(request)
    try:
        graph, prep = routing.prepare(request)
    except _EXPECTED as exc:
        raise _http_error(exc) from exc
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
        raise _http_error(exc) from exc
    return StreamingResponse(routing.stream(request, graph, prep), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/route", response_model=RouteResponse)
def plan_route(request: RouteRequest):
    _start(request)
    try:
        return routing.plan_route(request)
    except _EXPECTED as exc:
        raise _http_error(exc) from exc
