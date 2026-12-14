"""Presentation mode (api/showcase.py): the warm-ups are replaced, and a clock that tests move by hand."""
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from api import gpu_warm, network, regions, showcase
from api.advisor.tools import rag
from api.service import app

client = TestClient(app)
MIDDLE = {"region_id": "city_a", "lon": -71.06, "lat": 42.36}


@pytest.fixture
def warm(monkeypatch):
    """What each warm-up touched, a fake clock, a fresh state, and GPUs that stay off."""
    seen = {"areas": 0, "map": [], "knowledge": 0}
    clock = SimpleNamespace(now=1_000_000.0)

    def areas():
        seen["areas"] += 1
        return ["city_a", "state_b"]

    def ask(question):
        seen["knowledge"] += 1
        return []

    area = SimpleNamespace(warm=lambda lon, lat, rings, run: seen["map"].append((lon, lat, rings)) or 19)
    monkeypatch.setattr(showcase, "time", SimpleNamespace(time=lambda: clock.now, perf_counter=time.perf_counter))
    monkeypatch.setattr(showcase, "_state", {"on": False, "started": 0.0, "rag_at": 0.0, "warming": False, "steps": []})
    monkeypatch.setattr(network, "served", areas)
    monkeypatch.setattr(network, "of_region", lambda region_id: area if region_id == "city_a" else None)
    monkeypatch.setattr(regions, "list_regions", lambda names: [])
    monkeypatch.setattr(rag, "_fetch", ask)
    monkeypatch.setattr(gpu_warm, "get_min", lambda: 0)
    seen["clock"] = clock
    return seen


def later(warm, seconds):
    warm["clock"].now += seconds


def test_turning_on_warms_the_areas_the_middle_of_the_map_and_the_knowledge_base(warm):
    status = client.post("/showcase/on", json=MIDDLE).json()
    assert status["on"] and not status["warming"] and status["off_in_s"] == 3 * 3600
    assert {s["name"]: (s["ok"], s["detail"]) for s in status["steps"]} == {
        "areas": (True, "2 areas"), "map": (True, "19 tiles"), "knowledge": (True, "ready")}
    assert warm["areas"] == 1 and warm["map"] == [(-71.06, 42.36, 2)] and warm["knowledge"] == 1
    assert client.get("/showcase").json()["steps"] == status["steps"]


def test_without_an_area_in_the_middle_of_the_map_the_rest_is_warmed(warm):
    status = client.post("/showcase/on", json={}).json()
    assert status["on"] and all(s["ok"] for s in status["steps"])
    assert warm["map"] == [] and warm["areas"] == 1 and warm["knowledge"] == 1


def test_a_warm_up_that_fails_is_shown_and_the_others_still_count(warm, monkeypatch):
    monkeypatch.setattr(rag, "_fetch", lambda question: (_ for _ in ()).throw(httpx.ConnectError("down")))
    status = client.post("/showcase/on", json=MIDDLE).json()
    steps = {s["name"]: s for s in status["steps"]}
    assert status["on"] and steps["map"]["ok"] and steps["areas"]["ok"]
    assert not steps["knowledge"]["ok"] and steps["knowledge"]["detail"] == "ConnectError"


def test_the_tick_keeps_the_knowledge_base_warm_and_ends_it_after_three_hours(warm):
    client.post("/showcase/on", json=MIDDLE)
    asked = []
    for _ in range(3 * 60 - 1):
        later(warm, 60)
        assert client.post("/gpu/tick").status_code == 200
        asked.append(warm["knowledge"])
    assert client.get("/showcase").json()["on"]
    assert asked[2] == 1 and asked[3] == 2                  # asked again 4 minutes after the last time
    assert warm["knowledge"] == 1 + (3 * 60 - 1) // 4
    later(warm, 60)
    client.post("/gpu/tick")
    status = client.get("/showcase").json()
    assert not status["on"] and status["off_in_s"] is None and status["steps"] == []
    later(warm, 10 * 60)
    client.post("/gpu/tick")
    assert warm["knowledge"] == 1 + (3 * 60 - 1) // 4      # off: nothing more is asked


def test_turning_off_stops_the_ticks_from_warming(warm):
    client.post("/showcase/on", json=MIDDLE)
    assert not client.post("/showcase/off").json()["on"]
    later(warm, 30 * 60)
    client.post("/gpu/tick")
    assert warm["knowledge"] == 1 and not client.get("/showcase").json()["on"]


def test_turning_it_on_again_starts_three_hours_from_then(warm):
    client.post("/showcase/on", json=MIDDLE)
    later(warm, 2 * 3600)
    assert client.post("/showcase/on", json=MIDDLE).json()["off_in_s"] == 3 * 3600
    assert warm["map"] == [(-71.06, 42.36, 2)] * 2
