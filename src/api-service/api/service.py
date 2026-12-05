"""FastAPI application: health check, browser access, and API routers."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from api import network
from api.auth import require_user
from api.routers import advisor, geocode, gpu, memories, rag, regions, rides, route
from api.logging import RequestLoggingMiddleware, record_fields
from api.schemas import DEFAULT_REGION


@asynccontextmanager
async def lifespan(_):
    network.preload_in_background(DEFAULT_REGION)       # the default region's road tiles, before the first ride needs them
    yield


app = FastAPI(title="SmartPath API", description="Scenery preference parsing + tile scoring", version="v1", lifespan=lifespan)
# Firebase protects application routes; Cloud Run additionally enforces service IAM.
app.add_middleware(CORSMiddleware, allow_credentials=False, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(RequestLoggingMiddleware)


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
# GPU user actions verify Firebase; the scheduler tick retains its existing boundary.
app.include_router(gpu.router)


@app.get("/auth/me")
def get_identity(user=Depends(require_user)):
    return {"uid": user["uid"], "email": user.get("email"),
            "email_verified": user.get("email_verified", False),
            "is_anonymous": user.get("firebase", {}).get("sign_in_provider") == "anonymous"}

app.include_router(rides.router)
app.include_router(memories.router)
