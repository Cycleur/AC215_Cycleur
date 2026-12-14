"""FastAPI application: health check, browser access, and API routers."""
from fastapi import Depends, FastAPI
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

from api.auth import require_user
from api.routers import advisor, geocode, gpu, memories, profile, rag, regions, rides, route, showcase, street_photos
from api.logging import RequestLoggingMiddleware, record_fields

# Nothing is read at start-up: the road tiles, cells and scores of a ride are read when its two points are set
# (api/network.py), the same for every place.
app = FastAPI(title="SmartPath API", description="Scenery preference parsing + tile scoring", version="v1")
# Firebase protects application routes; Cloud Run additionally enforces service IAM.
app.add_middleware(CORSMiddleware, allow_credentials=False, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(RequestLoggingMiddleware)
# Route answers carry every cell's colour, megabytes of JSON on a long ride (p90 1.8 MB, December 2026): gzip them when
# the client asks. On GKE the Gateway sends route requests from the browser straight here (on Cloud Run the frontend's
# server unzips them). A stream stays a stream: each event is flushed as it is sent (Z_SYNC_FLUSH). Measured on a
# 15,000-cell Greater Boston ride: 0.52 MB down to 0.10 MB, and every event arrived as before.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)


@app.exception_handler(HTTPException)
async def http_error(request, error):
    record_fields(error_type=type(error.__cause__ or error).__name__)
    return await http_exception_handler(request, error)


@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    record_fields(error_type=type(error).__name__)
    return await request_validation_exception_handler(request, error)


@app.get("/")
def get_index():
    return {"message": "Welcome to the SmartPath API Service"}


app.include_router(regions.router, dependencies=[Depends(require_user)])
app.include_router(rag.router, dependencies=[Depends(require_user)])
app.include_router(route.router, dependencies=[Depends(require_user)])
app.include_router(advisor.router, dependencies=[Depends(require_user)])
app.include_router(geocode.router, dependencies=[Depends(require_user)])
app.include_router(street_photos.router, dependencies=[Depends(require_user)])
app.include_router(showcase.router, dependencies=[Depends(require_user)])
# GPU user actions verify Firebase; the scheduler tick retains its existing boundary.
app.include_router(gpu.router)


@app.get("/auth/me")
def get_identity(user=Depends(require_user)):
    return {"uid": user["uid"], "email": user.get("email"),
            "email_verified": user.get("email_verified", False),
            "is_anonymous": user.get("firebase", {}).get("sign_in_provider") == "anonymous"}

app.include_router(rides.router)
app.include_router(memories.router)
app.include_router(profile.router)
