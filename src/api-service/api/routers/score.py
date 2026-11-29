"""POST /score: one wish scored over every cell of a region (the heatmap). The app now plans routes instead (route.py);
the deployment check (src/deployment/cli.py --test --full) still uses this to score Boston end to end. pipeline.py
owns the scoring; this endpoint translates input and service failures."""
from fastapi import APIRouter, HTTPException

from api import model_client, pipeline, regions
from api.schemas import ScoreRequest, ScoreResponse

router = APIRouter()


@router.post("/score", response_model=ScoreResponse)
def post_score(request: ScoreRequest) -> ScoreResponse:
    # These synchronous handlers run in FastAPI's thread pool during cloud I/O.
    try:
        return pipeline.run_score(request.text, request.region_id)
    except regions.UnknownRegionError as exc:
        raise HTTPException(404, str(exc)) from exc
    except regions.RegionLoadError as exc:
        raise HTTPException(503, str(exc)) from exc
    except model_client.ModelTimeoutError as exc:
        raise HTTPException(504, str(exc)) from exc
    except model_client.ModelServiceError as exc:
        raise HTTPException(502, str(exc)) from exc
