"""Firebase user identity, independent of Cloud Run IAM or GKE ingress."""
import os
from functools import lru_cache

import firebase_admin
from firebase_admin import auth
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from api.logging import log_event


@lru_cache
def firebase_app():
    # ADC supports mounted credentials and Cloud Run / GKE workload identity.
    return firebase_admin.initialize_app(options={
        "projectId": os.environ.get("FIREBASE_PROJECT_ID", "organic-victory-508017-v9"),
    }, name="cycleur-auth")


def delete_login(uid):
    """Delete the rider's Firebase login, which also ends their sessions on every device. False if this service may not (it needs
    firebaseauth.users.delete): the browser then deletes the login itself, as it did before."""
    try:
        auth.delete_user(uid, app=firebase_app())
    except auth.UserNotFoundError:
        return True                                 # a retry after it worked
    except Exception as error:
        log_event("login_delete_failed", "The browser has to delete this login", severity="WARNING", error_type=type(error).__name__)
        return False
    return True


async def require_user(request: Request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in or continue as a guest.", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = await run_in_threadpool(auth.verify_id_token, token, app=firebase_app())
    except (auth.InvalidIdTokenError, auth.ExpiredIdTokenError, auth.RevokedIdTokenError,
            auth.UserDisabledError, auth.UserNotFoundError, ValueError) as error:
        raise HTTPException(401, "Invalid or expired sign-in token.", headers={"WWW-Authenticate": "Bearer"}) from error
    except Exception as error:
        # Credential/network failures fail closed without exposing server details.
        raise HTTPException(503, "Authentication is temporarily unavailable.") from error
    request.state.user = claims
    return claims
