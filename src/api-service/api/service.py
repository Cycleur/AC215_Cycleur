"""FastAPI application: health check, browser access, and API routers."""
from fastapi import Depends, FastAPI
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

from api.auth import require_user
from api.routers import advisor, geocode, gpu, memories, privacy, profile, rag, regions, rides, route, showcase, street_photos
from api.logging import RequestLoggingMiddleware, record_fields
from api.usage_analytics import UsageAnalyticsMiddleware

# Nothing is loaded at start-up. A ride's road tiles, cells and scores are read when its two points are set (api/network.py).
app = FastAPI(title="SmartPath API", description="Scenery preference parsing + tile scoring", version="v1")
# Firebase protects application routes; Cloud Run additionally enforces service IAM.
app.add_middleware(CORSMiddleware, allow_credentials=False, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(UsageAnalyticsMiddleware)       # before the next line, so inside it
app.add_middleware(RequestLoggingMiddleware)
# Route answers carry every cell's colour, megabytes of JSON on a long ride, so gzip them when the client asks.
# Streamed events are still flushed one by one. On a 15,000-cell Boston ride this cut 0.52 MB to 0.10 MB.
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
app.include_router(privacy.router)
