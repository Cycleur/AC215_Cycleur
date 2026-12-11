"""Place search with a fake TomTom and a fake Photon: no network."""
import httpx
import pytest
from fastapi.testclient import TestClient

from api import geocode
from api.service import app

client = TestClient(app)


def feature(name, lon, lat, **properties):
    return {"geometry": {"coordinates": [lon, lat]}, "properties": {"name": name, "city": "Boston", **properties}}


def result(kind, lat, lon, freeform, poi=None, **address):
    return {"type": kind, "position": {"lat": lat, "lon": lon}, "address": {"freeformAddress": freeform, **address},
            **({"poi": {"name": poi}} if poi else {})}


@pytest.fixture
def services(monkeypatch):
    """Answers of both services, set per test; every request sent is kept in "sent" as (service, url, params, headers)."""
    answer = {"features": [], "results": [], "photon_status": 200, "tomtom_status": 200, "sent": []}

    def get(url, params, timeout, headers=None):
        service = "tomtom" if "tomtom" in url else "photon"
        answer["sent"].append((service, url, params, headers))
        body = {"results": answer["results"]} if service == "tomtom" else {"features": answer["features"]}
        return httpx.Response(answer[f"{service}_status"], json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(geocode.httpx, "get", get)
    monkeypatch.setattr(geocode, "MIN_GAP_S", 0)
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    geocode.search.cache_clear()
    return answer


@pytest.fixture
def photon(services):
    return services


@pytest.fixture
def tomtom(services, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    return services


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
    answer = ask("  fenway   park ").json()
    places = answer["places"]
    assert answer["source"] == "photon"
    assert [(p["name"], p["detail"]) for p in places] == [("Fenway Park", "Jersey Street, Boston"), ("77 Massachusetts Avenue", "Boston")]
    service, _, params, headers = photon["sent"][0]
    assert service == "photon" and params["q"] == "fenway park" and headers == {"User-Agent": "Cycleur-course-project"}
    west, south, east, north = (float(v) for v in params["bbox"].split(","))
    assert -71.2 < west < -71.1 and 42.3 < south < north < 42.4 and -71.1 < east < -71.0


def test_answers_are_cached_and_failures_are_not(photon):
    photon["photon_status"] = 500
    assert ask("mit").status_code == 502 and "Tap the map" in ask("mit").json()["detail"] and len(photon["sent"]) == 2
    photon["photon_status"] = 200
    ask("mit"), ask("mit")
    assert len(photon["sent"]) == 3


def test_bad_input_and_unknown_region_are_refused_without_a_search(photon):
    assert ask("a").status_code == 422 and ask("x" * 101).status_code == 422
    assert client.post("/geocode", json={"q": "mit", "region_id": "../etc"}).status_code == 404
    assert photon["sent"] == []


def test_what_the_rider_types_is_not_logged(photon, capsys):
    ask("123 secret street")
    assert "secret street" not in capsys.readouterr().out


def test_with_a_key_tomtom_finds_places_streets_and_house_numbers_inside_the_area(tomtom):
    tomtom["results"] = [
        result("POI", 42.3467, -71.0972, "4 Jersey Street, Boston, MA 02215", poi="Fenway Park",
               streetNumber="4", streetName="Jersey Street", municipality="Boston"),
        result("POI", 42.3466, -71.0971, "4 Jersey Street, Boston, MA 02215", poi="Fenway Park",
               streetNumber="4", streetName="Jersey Street", municipality="Boston"),      # the same place twice
        result("Point Address", 42.35, -71.09, "77 Massachusetts Avenue, Cambridge, MA 02139"),
        result("Geography", 42.35, -71.08, "Back Bay, Boston, MA", entityType="Neighbourhood"),
        result("Street", 41.0, -70.0, "Fenway Road, Far Town, MA"),                         # outside the area
        result("POI", 42.35, -71.08, ""),                                                    # no name at all
    ]
    answer = ask("fenway park").json()
    places = answer["places"]
    assert answer["source"] == "tomtom"
    assert [(p["name"], p["detail"]) for p in places] == [
        ("Fenway Park", "4 Jersey Street, Boston"), ("77 Massachusetts Avenue", "Cambridge, MA"), ("Back Bay", "Boston, MA")]
    service, url, params, headers = tomtom["sent"][0]
    assert service == "tomtom" and url.endswith("/search/fenway%20park.json") and len(tomtom["sent"]) == 1
    assert params["key"] == "test-key" and params["typeahead"] == "true" and headers is None
    north, west = (float(v) for v in params["topLeft"].split(","))
    south, east = (float(v) for v in params["btmRight"].split(","))
    assert -71.2 < west < -71.1 and 42.3 < south < north < 42.4 and -71.1 < east < -71.0


def test_a_slash_in_the_name_stays_in_the_search(tomtom):
    ask("a/b")
    assert tomtom["sent"][0][1].endswith("/search/a%2Fb.json")


def test_when_tomtom_fails_photon_answers(tomtom):
    tomtom["tomtom_status"] = 403          # a quota or a key TomTom refuses
    tomtom["features"] = [feature("MIT", -71.09, 42.36)]
    answer = ask("mit").json()
    assert [p["name"] for p in answer["places"]] == ["MIT"] and answer["source"] == "photon"
    assert [s[0] for s in tomtom["sent"]] == ["tomtom", "photon"]


def test_when_both_fail_the_rider_is_told_to_tap_the_map(tomtom):
    tomtom["tomtom_status"], tomtom["photon_status"] = 500, 503
    response = ask("mit")
    assert response.status_code == 502 and "Tap the map" in response.json()["detail"]
    assert "test-key" not in response.text


def test_no_match_from_tomtom_is_an_answer(tomtom):
    assert ask("zzqx").json()["places"] == [] and [s[0] for s in tomtom["sent"]] == ["tomtom"]


def test_places_near_the_point_the_rider_looks_at_come_first(tomtom):
    tomtom["results"] = [result("POI", 42.35, -71.08, "1 Main St, Boston, MA", poi="Cafe")]
    body = {"q": "cafe", "region_id": "city_ma_boston_big", "near": {"lat": 42.351234, "lon": -71.081234}}
    assert client.post("/geocode", json=body).status_code == 200
    params = tomtom["sent"][0][2]
    assert (params["lat"], params["lon"]) == (42.351, -71.081)
    body["near"] = {"lat": 42.35104, "lon": -71.08096}       # 20 m away: the same search, from the cache
    client.post("/geocode", json=body)
    assert len(tomtom["sent"]) == 1


def test_photon_is_also_told_where_the_rider_looks(photon):
    client.post("/geocode", json={"q": "cafe", "region_id": "city_ma_boston_big", "near": {"lat": 42.35, "lon": -71.08}})
    params = photon["sent"][0][2]
    assert (params["lat"], params["lon"]) == (42.35, -71.08)


def test_several_regions_are_searched_at_once_and_places_between_them_left_out(tomtom, monkeypatch):
    boxes = {"east": (-72.0, 41.0, -70.0, 43.0), "west": (-124.0, 46.0, -117.0, 49.0)}

    def area(region_id):
        if region_id not in boxes:
            raise geocode.road_graph.UnknownGraphError(region_id)
        return boxes[region_id]

    monkeypatch.setattr(geocode, "area", area)
    tomtom["results"] = [result("POI", 42.0, -71.0, "", poi="East Park"), result("POI", 47.6, -122.3, "", poi="West Park"),
                         result("POI", 40.0, -100.0, "", poi="Kansas Park")]
    answer = client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": ["west", "east"]}).json()
    assert [p["name"] for p in answer["places"]] == ["East Park", "West Park"]
    params = tomtom["sent"][0][2]
    assert params["topLeft"] == "49.00000,-124.00000" and params["btmRight"] == "41.00000,-70.00000" and "lat" not in params
    assert client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": ["east", "../etc"]}).status_code == 404
    assert client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": []}).status_code == 422
