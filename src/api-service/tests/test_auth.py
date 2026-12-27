"""Authentication boundaries: never call route/model code for unauthenticated users."""
import pytest
from fastapi.testclient import TestClient
from firebase_admin import auth

from api import auth as identity
from api.service import app

client = TestClient(app)


@pytest.mark.parametrize("path,method", [("/regions", "get"), ("/route", "post"), ("/route/stream", "post"),
    ("/route/plan", "post"), ("/route/prescore", "post"), ("/geocode", "post"),
    ("/advisor/chat", "post"), ("/rag/chat", "post"), ("/auth/me", "get"),
    ("/gpu", "get"), ("/gpu/warm", "post"), ("/gpu/off", "post")])
def test_requires_firebase_user(path, method):
    response = getattr(client, method)(path)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_health_stays_public():
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("provider", ["anonymous", "password", "google.com"])
def test_verified_identity(monkeypatch, provider):
    marker = object()
    monkeypatch.setattr(identity, "firebase_app", lambda: marker)
    def verify(token, app):
        assert token == "firebase-token" and app is marker
        return {"uid": "user-a", "email": "test@example.com", "email_verified": True,
                "firebase": {"sign_in_provider": provider}}
    monkeypatch.setattr(auth, "verify_id_token", verify)
    result = client.get("/auth/me", headers={"Authorization": "Bearer firebase-token",
        "X-Serverless-Authorization": "Bearer service-token"})
    assert result.status_code == 200
    assert result.json() == {"uid": "user-a", "email": "test@example.com", "email_verified": True,
                              "is_anonymous": provider == "anonymous"}


@pytest.mark.parametrize("error", [auth.InvalidIdTokenError("wrong audience/signature"),
    auth.ExpiredIdTokenError("expired", None), ValueError("malformed")])
def test_invalid_tokens_fail_closed(monkeypatch, error):
    monkeypatch.setattr(identity, "firebase_app", lambda: object())
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(auth, "verify_id_token", fail)
    result = client.get("/auth/me", headers={"Authorization": "Bearer bad"})
    assert result.status_code == 401
    assert "wrong audience" not in result.text


def test_verifier_outage_is_safe(monkeypatch):
    def fail():
        raise RuntimeError("private credential path")
    monkeypatch.setattr(identity, "firebase_app", fail)
    response = client.get("/auth/me", headers={"Authorization": "Bearer token"})
    assert response.status_code == 503
    assert "private" not in response.text


def test_gpu_scheduler_tick_keeps_existing_access(monkeypatch):
    from api import gpu_warm
    monkeypatch.setattr(gpu_warm, "tick", lambda: {"on": False})
    assert client.post("/gpu/tick").status_code == 200


@pytest.mark.parametrize("path,method", [("/users/me","put"),("/users/me","delete"),("/rides","get"),("/rides/ride-1","get"),
    ("/rides/ride-1","put"),("/rides/ride-1","delete"),("/rides","delete"),("/rides/ride-1/versions","get"),
    ("/users/me/privacy","get"),("/users/me/privacy","put"),("/users/me/export","get")])
def test_history_endpoints_require_identity(path, method):
    assert getattr(client, method)(path).status_code == 401


@pytest.mark.parametrize("path,method", [("/score", "post"), ("/regions/city_ma_boston_big", "get"),
    ("/rag/ready", "get"), ("/rag/query", "post")])
def test_removed_legacy_endpoints_stay_removed(path, method):
    assert getattr(client, method)(path).status_code == 404
