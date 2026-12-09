"""Place search with a fake Photon: no network."""
import httpx
import pytest
from fastapi.testclient import TestClient

from api import geocode
from api.service import app

client = TestClient(app)


def feature(name, lon, lat, **properties):
    return {"geometry": {"coordinates": [lon, lat]}, "properties": {"name": name, "city": "Boston", **properties}}


@pytest.fixture
def photon(monkeypatch):
    sent, answer = [], {"features": [], "status": 200}

    def get(url, params, headers, timeout):
        sent.append({"url": url, "params": params, "headers": headers})
        return httpx.Response(answer["status"], json={"features": answer["features"]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(geocode.httpx, "get", get)
    monkeypatch.setattr(geocode, "MIN_GAP_S", 0)
    geocode.search.cache_clear()
    answer["sent"] = sent
    return answer


def ask(q):
    return client.post("/geocode", json={"q": q, "region_id": "city_ma_boston_big"})


def test_returns_named_places_inside_the_area_without_repeats(photon):
    photon["features"] = [
        feature("Fenway Park", -71.0972, 42.3467, street="Jersey Street"),
        feature("Fenway Park", -71.0971, 42.3466, street="Jersey Street"),      # the same place mapped twice
        feature("Far Away", -70.0, 41.0),
        feature(None, -71.09, 42.35, housenumber="77", street="Massachusetts Avenue"),
        feature(None, -71.09, 42.35),
    ]
    places = ask("  fenway   park ").json()["places"]
    assert [(p["name"], p["detail"]) for p in places] == [("Fenway Park", "Jersey Street, Boston"), ("77 Massachusetts Avenue", "Boston")]
    sent = photon["sent"][0]
    assert sent["params"]["q"] == "fenway park" and sent["headers"] == {"User-Agent": "Cycleur-course-project"}
    west, south, east, north = (float(v) for v in sent["params"]["bbox"].split(","))
    assert -71.2 < west < -71.1 and 42.3 < south < north < 42.4 and -71.1 < east < -71.0


def test_answers_are_cached_and_failures_are_not(photon):
    photon["status"] = 500
    assert ask("mit").status_code == 502 and "Tap the map" in ask("mit").json()["detail"] and len(photon["sent"]) == 2
    photon["status"] = 200
    ask("mit"), ask("mit")
    assert len(photon["sent"]) == 3


def test_bad_input_and_unknown_region_are_refused_without_a_search(photon):
    assert ask("a").status_code == 422 and ask("x" * 101).status_code == 422
    assert client.post("/geocode", json={"q": "mit", "region_id": "../etc"}).status_code == 404
    assert photon["sent"] == []


def test_what_the_rider_types_is_not_logged(photon, capsys):
    ask("123 secret street")
    assert "secret street" not in capsys.readouterr().out
