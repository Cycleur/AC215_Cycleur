"""GPU warm-up: Cloud Run and the clock are replaced, so minutes pass instantly."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api import gpu_warm
from api.service import app

client = TestClient(app)
PASSWORD = {"password": "test-pass"}


@pytest.fixture
def cloud(monkeypatch):
    """The Model Service's minimum on a fake Cloud Run, a clock that tests move by hand, and a fresh state."""
    run = {"min": 0, "changes": []}

    def set_min(count):
        run["min"] = count
        run["changes"].append(count)

    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(gpu_warm, "get_min", lambda: run["min"])
    monkeypatch.setattr(gpu_warm, "set_min", set_min)
    monkeypatch.setattr(gpu_warm, "time", SimpleNamespace(time=lambda: clock.now))
    monkeypatch.setattr(gpu_warm, "_state", {"on": False, "started": 0.0, "failures": 0, "locked_until": 0.0})
    monkeypatch.setenv("GPU_WARM_PASSWORD", "test-pass")
    run["clock"] = clock
    return run


def later(cloud, seconds):
    cloud["clock"].now += seconds


def test_warming_needs_the_password_and_sets_six_gpus(cloud):
    assert client.post("/gpu/warm", json={"password": "1234"}).status_code == 403
    assert cloud["changes"] == []
    status = client.post("/gpu/warm", json=PASSWORD).json()
    assert cloud["min"] == 6 and status["on"] and status["min_instances"] == 6
    assert status["starting"] and status["off_in_s"] == 90 * 60
    later(cloud, 61)
    assert not client.get("/gpu").json()["starting"]


def test_five_wrong_passwords_lock_warming_for_ten_minutes(cloud):
    for _ in range(5):
        assert client.post("/gpu/warm", json={"password": "0000"}).status_code == 403
    assert client.post("/gpu/warm", json=PASSWORD).status_code == 429       # even the right one
    later(cloud, 10 * 60 + 1)
    assert client.post("/gpu/warm", json=PASSWORD).status_code == 200


def test_on_for_an_hour_and_a_half_used_or_not_then_off(cloud):
    client.post("/gpu/warm", json=PASSWORD)
    for _ in range(90 - 1):
        later(cloud, 60)
        assert client.post("/gpu/tick").json()["on"]          # no ride for hours: still on
    assert client.get("/gpu").json()["off_in_s"] == 60 and cloud["min"] == 6
    later(cloud, 60)
    assert not client.post("/gpu/tick").json()["on"]
    assert cloud["min"] == 0 and cloud["changes"] == [6, 0]


def test_a_minimum_this_process_does_not_know_about_is_set_back_to_zero(cloud):
    cloud["min"] = 6                     # warmed before a restart of the API, or set by hand
    assert not client.post("/gpu/tick").json()["on"]
    assert cloud["min"] == 0
    assert client.post("/gpu/tick").status_code == 200 and cloud["changes"] == [0]     # nothing more to do


def test_turning_off_by_hand_needs_the_password(cloud):
    client.post("/gpu/warm", json=PASSWORD)
    assert client.post("/gpu/off", json={"password": "nope"}).status_code == 403 and cloud["min"] == 6
    assert not client.post("/gpu/off", json=PASSWORD).json()["on"] and cloud["min"] == 0


def test_without_a_password_on_the_server_warming_is_off(cloud, monkeypatch):
    monkeypatch.delenv("GPU_WARM_PASSWORD")
    assert client.post("/gpu/warm", json=PASSWORD).status_code == 503
    assert not client.get("/gpu").json()["configured"] and cloud["changes"] == []


def test_a_cloud_run_failure_is_reported_and_nothing_stays_on(cloud, monkeypatch):
    monkeypatch.setattr(gpu_warm, "set_min", lambda count: (_ for _ in ()).throw(RuntimeError("permission denied")))
    assert client.post("/gpu/warm", json=PASSWORD).status_code == 502
    assert not client.get("/gpu").json()["on"]
