"""Consented usage records from the server (api/usage_analytics.py). Requests here go through the real sign-in check."""
import json

import pytest
from fastapi.testclient import TestClient

from api import auth, privacy_store as privacy, road_graph, routing, usage_analytics
from api.auth import require_user
from api.logging import record_fields
from api.service import app

UID = "rider-1"
client = TestClient(app)
PLACE = {"lat": 42.3601, "lon": -71.0589}


@pytest.fixture(autouse=True)
def signed_in(monkeypatch):
    app.dependency_overrides.pop(require_user, None)
    monkeypatch.setattr(auth, "firebase_app", lambda: "app")
    monkeypatch.setattr(auth.auth, "verify_id_token", lambda token, app: {"uid": token})


def records(database):
    return [v for k, v in database.data.items() if k.startswith("analytics_usage/")]


def ask(monkeypatch):
    def plan(*args, **kwargs):
        record_fields(llm_calls=2, llm_prompt_tokens=900, region="boston")
        raise road_graph.NoRouteError("Pick another place.", "too_far_from_road")
    monkeypatch.setattr(routing, "plan", plan)
    return client.post("/route/plan", headers={"Authorization": f"Bearer {UID}"}, json={"origin": PLACE, "destination": PLACE})


def test_nothing_is_recorded_without_consent(database, monkeypatch):
    ask(monkeypatch)
    privacy.set_consent(UID, False, privacy.POLICY_VERSION)
    ask(monkeypatch)
    assert records(database) == []


def test_an_allowed_request_is_recorded_under_the_random_id_only(database, monkeypatch):
    analytics_id = privacy.set_consent(UID, True, privacy.POLICY_VERSION)["analytics"]["analytics_id"]
    ask(monkeypatch)
    [kept] = records(database)
    assert kept["analytics_id"] == analytics_id and kept["feature"] == "route_plan"
    assert set(kept) <= {"analytics_id", "feature", "outcome", "latency_ms", "at", "expires_at", *usage_analytics.AMOUNTS}
    assert (kept["expires_at"] - kept["at"]).days == 60
    text = json.dumps(kept, default=str)
    assert UID not in text and "42.36" not in text


def test_other_requests_and_refused_ones_are_not_recorded(database):
    privacy.set_consent(UID, True, privacy.POLICY_VERSION)
    client.get("/users/me/privacy", headers={"Authorization": f"Bearer {UID}"})
    assert client.post("/route/plan", json={"origin": PLACE, "destination": PLACE}).status_code == 401
    assert records(database) == []


def test_only_listed_whole_numbers_are_kept(database):
    privacy.set_consent(UID, True, privacy.POLICY_VERSION)
    assert usage_analytics.record(UID, "assistant", "success", 12.6, {
        "llm_calls": 2, "llm_prompt_tokens": 900, "model_compute_ms": 3.7, "cpu_ms": "42 Elm St", "region": "boston", "request_id": "r1"})
    [kept] = records(database)
    assert {k: v for k, v in kept.items() if k not in ("analytics_id", "at", "expires_at")} == {
        "feature": "assistant", "outcome": "success", "latency_ms": 13, "llm_calls": 2, "llm_prompt_tokens": 900, "model_compute_ms": 4}


def test_an_old_policy_a_withdrawal_and_a_deleted_account_all_stop_it(database, monkeypatch):
    privacy.set_consent(UID, True, privacy.POLICY_VERSION)
    with monkeypatch.context() as patch:
        patch.setattr(privacy, "POLICY_VERSION", "2999-01-01")
        assert not usage_analytics.record(UID, "assistant", "success", 1, {})
    user = database.data[f"users/{UID}"]
    database.data[f"users/{UID}"] = {**user, "deleted": True}
    assert not usage_analytics.record(UID, "assistant", "success", 1, {})
    database.data[f"users/{UID}"] = user
    privacy.set_consent(UID, False, privacy.POLICY_VERSION)
    assert not usage_analytics.record(UID, "assistant", "success", 1, {}) and records(database) == []


def test_a_storage_failure_never_reaches_the_rider(database, monkeypatch, capsys):
    def broken(*args):
        raise RuntimeError(f"no access for {UID}")
    before = ask(monkeypatch).status_code
    monkeypatch.setattr(usage_analytics, "record", broken)
    assert ask(monkeypatch).status_code == before
    out = capsys.readouterr().out
    assert "usage_analytics_failed" in out and UID not in out


def test_the_download_holds_the_usage_records(database):
    privacy.set_consent(UID, True, privacy.POLICY_VERSION)
    usage_analytics.record(UID, "assistant", "success", 1, {"llm_calls": 1})
    exported = client.get("/users/me/export", headers={"Authorization": f"Bearer {UID}"}).json()
    assert [u["feature"] for u in exported["usage"]] == ["assistant"]
