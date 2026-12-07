"""The places along a route worth a street photo (route_search.spots) and the photo lookup (street_photos), with no network."""
import time

import h3
import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import road_graph, route_search, street_photos
from api.road_graph import Graph
from api.service import app

client = TestClient(app)
KX, KY = road_graph.metres_per_degree(42.35)


def line(lengths):
    """A straight road east from (-71.10, 42.35) of edges with the given lengths in metres."""
    xs = np.concatenate([[0], np.cumsum(lengths)])
    lon, lat = -71.10 + xs / KX, np.full(len(xs), 42.35)
    cells = [[h3.latlng_to_cell(42.35, -71.10 + (xs[i] + xs[i + 1]) / 2 / KX, 10)] for i in range(len(lengths))]
    geometry = [[lon[i], lat[i], lon[i + 1], lat[i + 1]] for i in range(len(lengths))]
    n = len(lengths)
    return Graph(lon, lat, np.arange(n), np.arange(1, n + 1), np.array(lengths, float), cells, geometry)


def test_the_spots_are_the_best_fitting_roads_spread_along_the_route():
    g = line([150] * 6)
    mis = np.array([0.10, 0.05, 0.90, 0.20, 0.30, 0.08])
    found = route_search.spots(g, list(range(6)), mis)
    assert [round(a) for _, _, _, a in found] == [225, 825, 525]       # e0 and e4 are too near a better one; e2 fits too badly
    assert [round(m, 2) for _, _, m, _ in found] == [0.95, 0.92, 0.80]
    assert all(abs(lat - 42.35) < 1e-9 for _, lat, _, _ in found)
    lon_of = {round(a): lo for lo, _, _, a in found}
    assert lon_of[225] == pytest.approx(-71.10 + 225 / KX, abs=1e-6)


def test_the_spots_keep_to_the_limit_and_to_the_roads_that_fit():
    g = line([300] * 12)
    assert len(route_search.spots(g, list(range(12)), np.full(12, 0.1), k=3)) == 3
    assert route_search.spots(g, list(range(12)), np.full(12, 0.5)) == []         # nothing fits: no spots (0.5 is also "not scored")
    assert route_search.spots(g, list(range(12)), np.full(12, np.nan)) == []
    assert route_search.spots(g, [], np.full(12, 0.1)) == []


def test_a_road_ridden_twice_is_not_a_second_spot():
    g = line([300] * 4)
    out_and_back = [0, 1, 1, 0]                    # the route comes back the way it went
    found = route_search.spots(g, out_and_back, np.array([0.1, 0.05, 0.9, 0.9]))
    assert len(found) == 2 and len({round(lo, 5) for lo, _, _, _ in found}) == 2


def image(id, dlat_m=0.0, dlon_m=0.0, years=0.0, pano=False, thumb=True):
    return {"id": id, "computed_geometry": {"coordinates": [-71.10 + dlon_m / KX, 42.35 + dlat_m / KY]}, "is_pano": pano,
            "captured_at": int((time.time() - years * 365.25 * 86400) * 1000), "thumb_256_url": f"https://x/{id}-256" if thumb else None,
            "thumb_1024_url": f"https://x/{id}-1024"}


def test_the_photo_is_a_near_one_that_is_not_a_panorama():
    photos = [image("pano", 1, pano=True), image("far", 80), image("blank", 2, thumb=False), image("ok", 12)]
    best = street_photos.pick(photos, 42.35, -71.10)
    assert best["id"] == "ok" and best["thumb"] == "https://x/ok-256" and best["large"] == "https://x/ok-1024"
    assert best["link"] == "https://www.mapillary.com/app/?pKey=ok" and 11 < best["distance_m"] < 13
    assert street_photos.pick([image("far", 80), image("pano", 1, pano=True)], 42.35, -71.10) is None
    assert street_photos.pick([], 42.35, -71.10) is None


def test_a_newer_photo_beats_an_older_one_about_as_near():
    old, new = image("old", 10, years=6), image("new", 18, years=0.1)
    assert street_photos.pick([old, new], 42.35, -71.10)["id"] == "new"
    assert street_photos.pick([image("old", 5, years=6), image("new", 60, years=0.1)], 42.35, -71.10)["id"] == "old"     # too far to be a candidate


@pytest.fixture
def mapillary(monkeypatch):
    monkeypatch.setenv("MAPILLARY_TOKEN", "test-token")
    street_photos._cache.clear()
    asked = []
    answer = {"images": {}, "fail": False}

    def fetch(lat, lon):
        asked.append((round(lat, 5), round(lon, 5)))
        if answer["fail"]:
            raise street_photos.PhotosUnavailable("down")
        return answer["images"].get(round(lat, 3), [])

    monkeypatch.setattr(street_photos, "_fetch", fetch)
    answer["asked"] = asked
    return answer


def ask(*places):
    return client.post("/street-photos", json={"places": [{"lat": a, "lon": b} for a, b in places]})


def test_each_place_gets_its_photo_or_null_and_a_repeat_is_not_asked_again(mapillary):
    mapillary["images"] = {42.35: [image("a", 3)]}
    answer = ask((42.35, -71.10), (42.36, -71.10))
    assert answer.status_code == 200
    first, second = answer.json()["photos"]
    assert first["id"] == "a" and second is None
    ask((42.35, -71.10))
    assert len(mapillary["asked"]) == 2


def test_one_failing_place_is_null(mapillary, monkeypatch):
    original = street_photos._fetch

    def flaky(lat, lon):
        if round(lat, 3) == 42.36:
            raise street_photos.PhotosUnavailable("down")
        return original(lat, lon)

    mapillary["images"] = {42.35: [image("a", 3)]}
    monkeypatch.setattr(street_photos, "_fetch", flaky)
    first, second = ask((42.35, -71.10), (42.36, -71.10)).json()["photos"]
    assert first["id"] == "a" and second is None


def test_when_every_place_fails_the_service_is_unavailable(mapillary):
    mapillary["fail"] = True
    answer = ask((42.35, -71.10), (42.36, -71.10))
    assert answer.status_code == 503 and answer.json()["detail"] == "down"


def test_without_a_token_there_are_no_photos_and_the_service_says_so(monkeypatch):
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    answer = ask((42.35, -71.10))
    assert answer.status_code == 503 and "not set up" in answer.json()["detail"]


def test_too_many_places_or_a_bad_place_is_refused():
    assert ask(*[(42.35, -71.10)] * 13).status_code == 422
    assert ask((95.0, -71.10)).status_code == 422
