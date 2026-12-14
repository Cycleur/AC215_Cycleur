"""Place search with a fake Google Places and a fake TomTom: no network, no credentials."""
import httpx
import pytest
from fastapi.testclient import TestClient

from api import geocode
from api.service import app

client = TestClient(app)


def prediction(place_id, main, secondary, lat, lon):
    """A Google Autocomplete suggestion and, for Place Details, where the place is."""
    return {"placeId": place_id, "main": main, "secondary": secondary, "lat": lat, "lon": lon}


def result(kind, lat, lon, freeform, poi=None, **address):
    return {"type": kind, "position": {"lat": lat, "lon": lon}, "address": {"freeformAddress": freeform, **address},
            **({"poi": {"name": poi}} if poi else {})}


@pytest.fixture
def services(monkeypatch):
    """Answers of both services, set per test; every request sent is kept in "sent" as (service, url, body or params,
    headers). Google answers are "predictions"; TomTom answers are "results"."""
    answer = {"predictions": [], "results": [], "google_status": 200, "details_status": 200, "tomtom_status": 200,
              "sent": []}

    def respond(status, url, body):
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    def post(url, json, timeout, headers):
        answer["sent"].append(("google", url, json, headers))
        suggestions = [{"placePrediction": {"placeId": p["placeId"], "structuredFormat": {
            "mainText": {"text": p["main"]}, "secondaryText": {"text": p["secondary"]}}}} for p in answer["predictions"]]
        suggestions.append({"queryPrediction": {"text": {"text": "a search, not a place"}}})
        return respond(answer["google_status"], url, {"suggestions": suggestions})

    def get(url, timeout, params=None, headers=None):
        if "places.googleapis.com" in url:
            answer["sent"].append(("details", url, params, headers))
            place = next(p for p in answer["predictions"] if url.endswith("/" + p["placeId"]))
            return respond(answer["details_status"], url, {"location": {"latitude": place["lat"], "longitude": place["lon"]}})
        answer["sent"].append(("tomtom", url, params, headers))
        return respond(answer["tomtom_status"], url, {"results": answer["results"]})

    monkeypatch.setattr(geocode.httpx, "post", post)
    monkeypatch.setattr(geocode.httpx, "get", get)
    monkeypatch.setattr(geocode, "_google_headers", lambda fields: {"X-Goog-FieldMask": fields})
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES", raising=False)
    geocode.search.cache_clear()
    return answer


@pytest.fixture
def google(services):
    return services


@pytest.fixture
def tomtom(services, monkeypatch):
    """Google off: TomTom alone."""
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_PLACES", "off")
    return services


def ask(q, **body):
    return client.post("/geocode", json={"q": q, "region_id": "city_ma_boston_big", **body})


def sent(services, service):
    return [s for s in services["sent"] if s[0] == service]


def test_google_finds_places_inside_the_area_without_repeats(google):
    google["predictions"] = [
        prediction("fenway", "Fenway Park", "Jersey Street, Boston, MA, USA", 42.3467, -71.0972),
        prediction("fenway2", "Fenway Park", "Jersey Street, Boston, MA, USA", 42.3466, -71.0971),   # the same place twice
        prediction("mit", "77 Massachusetts Avenue", "Cambridge, MA 02139, USA", 42.359, -71.094),
        prediction("far", "Far Away", "Nantucket, MA, USA", 41.0, -70.0),                           # outside the area
    ]
    answer = ask("  fenway   park ").json()
    assert answer["source"] == "google"
    assert [(p["name"], p["detail"]) for p in answer["places"]] == [
        ("Fenway Park", "Jersey Street, Boston, MA"), ("77 Massachusetts Avenue", "Cambridge, MA")]
    (_, url, body, headers), = sent(google, "google")
    assert url.endswith("places:autocomplete") and body["input"] == "fenway park" and "locationBias" not in body
    box = body["locationRestriction"]["rectangle"]
    assert -71.2 < box["low"]["longitude"] < -71.1 and 42.3 < box["low"]["latitude"] < box["high"]["latitude"] < 42.4
    assert -71.1 < box["high"]["longitude"] < -71.0
    assert "placePrediction" in headers["X-Goog-FieldMask"]
    details = sent(google, "details")
    assert len(details) == 4 and all(h["X-Goog-FieldMask"] == "location" for *_, h in details)   # the Essentials price


def test_places_near_the_point_the_rider_looks_at_come_first(google):
    google["predictions"] = [prediction("cafe", "Cafe", "Boston, MA, USA", 42.35, -71.08)]
    assert ask("cafe", near={"lat": 42.351234, "lon": -71.081234}).status_code == 200
    body = sent(google, "google")[0][2]
    assert "locationRestriction" not in body
    circle = body["locationBias"]["circle"]
    assert circle["center"] == {"latitude": 42.351, "longitude": -71.081} and circle["radius"] == geocode.BIAS_RADIUS_M
    ask("cafe", near={"lat": 42.35104, "lon": -71.08096})      # 20 m away: the same search, from the cache
    assert len(sent(google, "google")) == 1


def test_no_match_from_google_is_an_answer(google, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    answer = ask("zzqx").json()
    assert answer == {"places": [], "source": "google"} and [s[0] for s in google["sent"]] == ["google"]


def test_when_google_fails_tomtom_answers_and_the_failure_is_logged(google, monkeypatch, capsys):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    google["google_status"] = 403          # the API not enabled, or no permission
    google["results"] = [result("POI", 42.36, -71.09, "77 Massachusetts Avenue, Cambridge, MA", poi="MIT")]
    answer = ask("secret place").json()
    assert [p["name"] for p in answer["places"]] == ["MIT"] and answer["source"] == "tomtom"
    assert [s[0] for s in google["sent"]] == ["google", "tomtom"]
    out = capsys.readouterr().out
    assert '"event": "place_search_failed"' in out and '"service": "google"' in out and '"status_code": 403' in out
    assert "secret place" not in out


def test_one_place_without_its_location_is_left_out_all_of_them_is_a_failure(google, monkeypatch):
    google["predictions"] = [prediction("a", "A", "Boston, MA, USA", 42.35, -71.08),
                             prediction("b", "B", "Boston, MA, USA", 42.35, -71.07)]
    real_get = geocode.httpx.get

    def get(url, timeout, params=None, headers=None):
        response = real_get(url, timeout, params, headers)
        if url.endswith("/a"):
            return httpx.Response(500, request=response.request)
        return response

    monkeypatch.setattr(geocode.httpx, "get", get)
    assert [p["name"] for p in ask("ab").json()["places"]] == ["B"]
    google["details_status"] = 500         # every place: Google failed, and there is no TomTom key
    response = ask("abc")
    assert response.status_code == 502 and "Tap the map" in response.json()["detail"]


def test_answers_are_cached_and_failures_are_not(google):
    google["google_status"] = 500
    assert ask("mit").status_code == 502 and "Tap the map" in ask("mit").json()["detail"]
    assert len(sent(google, "google")) == 2
    google["google_status"] = 200
    ask("mit"), ask("mit")
    assert len(sent(google, "google")) == 3


def test_without_credentials_tomtom_answers(google, monkeypatch):
    def no_credentials(fields):
        raise RuntimeError("GCP_PROJECT is not set")

    monkeypatch.setattr(geocode, "_google_headers", no_credentials)
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    google["results"] = [result("POI", 42.36, -71.09, "", poi="MIT")]
    assert ask("mit").json()["source"] == "tomtom"


def test_bad_input_and_unknown_region_are_refused_without_a_search(google):
    assert ask("a").status_code == 422 and ask("x" * 101).status_code == 422
    assert client.post("/geocode", json={"q": "mit", "region_id": "../etc"}).status_code == 404
    assert google["sent"] == []


def test_what_the_rider_types_is_not_logged(google, capsys):
    ask("123 secret street")
    assert "secret street" not in capsys.readouterr().out


def test_tomtom_finds_places_streets_and_house_numbers_inside_the_area(tomtom):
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
    assert answer["source"] == "tomtom"
    assert [(p["name"], p["detail"]) for p in answer["places"]] == [
        ("Fenway Park", "4 Jersey Street, Boston"), ("77 Massachusetts Avenue", "Cambridge, MA"), ("Back Bay", "Boston, MA")]
    (service, url, params, headers), = tomtom["sent"]
    assert service == "tomtom" and url.endswith("/search/fenway%20park.json")
    assert params["key"] == "test-key" and params["typeahead"] == "true" and headers is None
    north, west = (float(v) for v in params["topLeft"].split(","))
    south, east = (float(v) for v in params["btmRight"].split(","))
    assert -71.2 < west < -71.1 and 42.3 < south < north < 42.4 and -71.1 < east < -71.0


def test_a_slash_in_the_name_stays_in_the_tomtom_search(tomtom):
    ask("a/b")
    assert tomtom["sent"][0][1].endswith("/search/a%2Fb.json")


def test_tomtom_is_also_told_where_the_rider_looks(tomtom):
    tomtom["results"] = [result("POI", 42.35, -71.08, "1 Main St, Boston, MA", poi="Cafe")]
    ask("cafe", near={"lat": 42.351234, "lon": -71.081234})
    params = tomtom["sent"][0][2]
    assert (params["lat"], params["lon"]) == (42.351, -71.081)


def test_when_every_service_fails_the_rider_is_told_to_tap_the_map(google, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    google["google_status"], google["tomtom_status"] = 500, 503
    response = ask("mit")
    assert response.status_code == 502 and "Tap the map" in response.json()["detail"]
    assert "test-key" not in response.text


def test_several_regions_are_searched_at_once_and_places_between_them_left_out(google, monkeypatch):
    boxes = {"east": (-72.0, 41.0, -70.0, 43.0), "west": (-124.0, 46.0, -117.0, 49.0)}

    def area(region_id):
        if region_id not in boxes:
            raise geocode.road_graph.UnknownGraphError(region_id)
        return boxes[region_id]

    monkeypatch.setattr(geocode, "area", area)
    google["predictions"] = [prediction("e", "East Park", "MA, USA", 42.0, -71.0),
                             prediction("w", "West Park", "WA, USA", 47.6, -122.3),
                             prediction("k", "Kansas Park", "KS, USA", 40.0, -100.0)]
    answer = client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": ["west", "east"]}).json()
    assert [p["name"] for p in answer["places"]] == ["East Park", "West Park"]
    box = sent(google, "google")[0][2]["locationRestriction"]["rectangle"]
    assert box == {"low": {"latitude": 41.0, "longitude": -124.0}, "high": {"latitude": 49.0, "longitude": -70.0}}
    assert client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": ["east", "../etc"]}).status_code == 404
    assert client.post("/geocode", json={"q": "park", "region_id": "east", "region_ids": []}).status_code == 422


# ---- A tapped point's name ----------------------------------------------------------------------------------------------

@pytest.fixture
def naming(monkeypatch):
    """Nearby Search and TomTom's reverse geocoding, faked: "nearby" is Google's places, "addresses" TomTom's."""
    answer = {"nearby": [], "addresses": [], "google_status": 200, "tomtom_status": 200, "sent": []}

    def respond(status, url, body):
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    def post(url, json, timeout, headers):
        answer["sent"].append(("google", url, json, headers))
        return respond(answer["google_status"], url, {"places": answer["nearby"]})

    def get(url, timeout, params=None, headers=None):
        answer["sent"].append(("tomtom", url, params, headers))
        return respond(answer["tomtom_status"], url, {"addresses": answer["addresses"]})

    monkeypatch.setattr(geocode.httpx, "post", post)
    monkeypatch.setattr(geocode.httpx, "get", get)
    monkeypatch.setattr(geocode, "_google_headers", lambda fields: {"X-Goog-FieldMask": fields})
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES", raising=False)
    geocode._named.cache_clear()
    return answer


def name(lat=42.3601, lon=-71.0942):
    return client.post("/geocode/reverse", json={"lat": lat, "lon": lon})


def test_a_tapped_point_is_named_by_the_nearest_place(naming):
    naming["nearby"] = [{"displayName": {"text": "Lobby 7"}, "shortFormattedAddress": "77 Massachusetts Ave, Cambridge, MA 02139"}]
    answer = name()
    assert answer.status_code == 200
    assert answer.json() == {"name": "Lobby 7", "detail": "77 Massachusetts Ave, Cambridge, MA"}
    url, body = naming["sent"][0][1], naming["sent"][0][2]
    assert url == geocode.NEARBY_URL and body["rankPreference"] == "DISTANCE"
    assert body["locationRestriction"]["circle"]["radius"] == geocode.NAME_RADIUS_M


def test_with_no_place_near_it_tomtom_names_the_street(naming, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    naming["addresses"] = [{"address": {"streetName": "Vassar Street", "municipality": "Cambridge", "freeformAddress": "Vassar Street, Cambridge, MA"}}]
    assert name().json() == {"name": "Vassar Street", "detail": "Cambridge"}
    assert [s[0] for s in naming["sent"]] == ["google", "tomtom"]


def test_nothing_named_there_is_an_answer_and_cached(naming):
    assert name().json() == {"name": None, "detail": ""}
    name()
    assert len(naming["sent"]) == 1      # the same spot again: from the cache


def test_when_no_service_answers_the_point_stays_a_pin_and_is_asked_again(naming, capsys):
    naming["google_status"] = 403
    assert name().json() == {"name": None, "detail": ""}
    name()
    assert len(naming["sent"]) == 2      # a failure is not cached
    assert "place_search_failed" in capsys.readouterr().out


def test_a_point_off_the_globe_is_refused_without_a_lookup(naming):
    assert name(lat=120).status_code == 422
    assert naming["sent"] == []
