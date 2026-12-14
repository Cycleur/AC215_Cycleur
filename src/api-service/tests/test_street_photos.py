"""The places along a route worth a street photo (route_search.spots) and the photo lookup (street_photos), with no network."""
import time

import h3
import httpx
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
            "thumb_1024_url": f"https://x/{id}-1024", "thumb_2048_url": f"https://x/{id}-2048", "compass_angle": 370.0}


def test_the_photo_is_a_near_one_with_a_picture():
    photos = [image("far", 80), image("blank", 2, thumb=False), image("ok", 12)]
    best = street_photos.pick(photos, 42.35, -71.10)
    assert best["id"] == "ok" and best["thumb"] == "https://x/ok-256" and best["large"] == "https://x/ok-1024"
    assert best["link"] == "https://www.mapillary.com/app/?pKey=ok" and 11 < best["distance_m"] < 13
    assert best["is_pano"] is False and best["pano"] is None and best["compass"] == 10.0
    assert street_photos.pick([image("far", 80)], 42.35, -71.10) is None
    assert street_photos.pick([], 42.35, -71.10) is None


def test_a_panorama_about_as_near_is_preferred_and_brings_its_whole_picture():
    best = street_photos.pick([image("flat", 12), image("pano", 25, pano=True)], 42.35, -71.10)
    assert best["id"] == "pano" and best["is_pano"] is True and best["pano"] == "https://x/pano-2048"
    assert street_photos.pick([image("flat", 3), image("pano", 30, pano=True)], 42.35, -71.10)["id"] == "flat"
    assert street_photos.pick([image("flat", 12), image("pano", 45, pano=True)], 42.35, -71.10)["id"] == "flat"   # too far
    small = dict(image("pano", 5, pano=True), thumb_2048_url=None)
    assert street_photos.pick([small], 42.35, -71.10)["pano"] == "https://x/pano-1024"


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


SEQUENCE = [str(i) for i in range(100, 120)]          # one Mapillary sequence of 20 photos, in the order they were taken


def detail(image_id):
    k = int(image_id) - 100
    return {"id": image_id, "computed_geometry": {"type": "Point", "coordinates": [-71.10 + 10 * k / KX, 42.35]},
            "captured_at": 1700000000000 + 2000 * k, "compass_angle": 90.0, "is_pano": False,
            "thumb_256_url": f"https://x/{image_id}-256", "thumb_1024_url": f"https://x/{image_id}-1024",
            "creator": {"username": "rider", "id": "7"}}


@pytest.fixture
def graph(monkeypatch):
    """Mapillary's Graph API as far as sequences go, with every request it gets recorded; never the network."""
    monkeypatch.setenv("MAPILLARY_TOKEN", "test-token")
    for cache in (street_photos._sequence_of, street_photos._sequences, street_photos._details):
        cache.clear()
    fake = {"asked": [], "broken": set(), "blank": set(), "pano": set(), "down": False, "garbled": False}

    def get(url, params=None, headers=None, timeout=None):
        path = url.removeprefix(street_photos.GRAPH + "/")
        fake["asked"].append((path, dict(params or {})))
        request = httpx.Request("GET", url)
        if fake["down"]:
            return httpx.Response(500, request=request)
        if fake["garbled"]:
            return httpx.Response(200, content=b"<html>", request=request)
        if path == "image_ids":
            assert params == {"sequence_id": "seq-1"}
            return httpx.Response(200, json={"data": [{"id": i} for i in SEQUENCE]}, request=request)
        if path not in SEQUENCE:
            return httpx.Response(400, json={"error": {"message": "Object does not exist", "type": "GraphMethodException",
                                                       "code": 100}}, request=request)
        if params["fields"] == "sequence":
            return httpx.Response(200, json={"id": path, "sequence": "seq-1"}, request=request)
        if path in fake["broken"]:
            return httpx.Response(502, request=request)
        image = detail(path)
        if path in fake["blank"]:
            image["thumb_256_url"] = None
        if path in fake["pano"]:
            image.update(is_pano=True, thumb_2048_url=f"https://x/{path}-2048")
        return httpx.Response(200, json=image, request=request)

    monkeypatch.setattr(street_photos.httpx, "get", get)
    return fake


def walk(image_id, around=None):
    return client.get(f"/street-photos/{image_id}/sequence", params={} if around is None else {"around": around})


def test_the_sequence_is_the_photos_either_side_in_order(graph):
    answer = walk("110", around=3)
    assert answer.status_code == 200
    body = answer.json()
    assert body["sequence_id"] == "seq-1" and body["total"] == 20 and body["start"] == 7 and body["index"] == 3
    assert [p["id"] for p in body["images"]] == ["107", "108", "109", "110", "111", "112", "113"]
    assert [p["at"] for p in body["images"]] == list(range(7, 14))
    assert body["images"][3] == {"id": "110", "at": 10, "lat": pytest.approx(42.35), "lon": pytest.approx(-71.10 + 100 / KX),
                                 "compass": 90.0, "captured_at": 1700000020000, "is_pano": False,
                                 "thumb": "https://x/110-256", "large": "https://x/110-1024", "pano": None, "creator": "rider",
                                 "link": "https://www.mapillary.com/app/?pKey=110"}


def test_a_panorama_in_the_sequence_brings_its_whole_picture(graph):
    graph["pano"] = {"111"}
    images = walk("110", around=1).json()["images"]
    assert [(p["id"], p["is_pano"], p["pano"]) for p in images] == [("109", False, None), ("110", False, None),
                                                                  ("111", True, "https://x/111-2048")]


def test_the_window_is_cut_at_either_end_of_the_sequence(graph):
    body = walk("102", around=5).json()
    assert body["start"] == 0 and body["index"] == 2 and body["total"] == 20
    assert [p["at"] for p in body["images"]] == list(range(0, 8))
    body = walk("118", around=5).json()
    assert body["start"] == 13 and body["index"] == 5
    assert [p["id"] for p in body["images"]] == [str(i) for i in range(113, 120)]
    assert len(walk("110").json()["images"]) == 20          # 12 either side by default: the whole sequence here


def test_a_neighbour_mapillary_cannot_give_is_left_out_and_the_gaps_show(graph):
    graph["broken"] = {"107", "111"}
    graph["blank"] = {"112"}
    body = walk("110", around=3).json()
    assert [p["at"] for p in body["images"]] == [8, 9, 10, 13]
    assert body["start"] == 8 and body["index"] == 2 and body["images"][body["index"]]["id"] == "110"


def test_the_photo_asked_for_failing_is_unavailable_and_one_without_a_picture_is_not_found(graph):
    graph["broken"] = {"110"}
    answer = walk("110", around=3)
    assert answer.status_code == 503 and answer.json()["detail"] == "Street photos could not be loaded."
    graph["blank"] = {"105"}
    assert walk("105", around=3).status_code == 404


def test_an_unknown_photo_is_not_found(graph):
    answer = walk("999", around=3)
    assert answer.status_code == 404 and "no such" in answer.json()["detail"]


def test_a_bad_id_or_window_is_refused_before_mapillary_is_asked(graph):
    for bad in ("abc", "12a", "-1", "1" * 21, "1.5", "110%0A", "110%20"):
        assert walk(bad).status_code == 422, bad
    assert walk("110", around=0).status_code == 422
    assert walk("110", around=31).status_code == 422
    assert graph["asked"] == []


def test_without_a_token_the_sequence_is_unavailable(graph, monkeypatch):
    monkeypatch.delenv("MAPILLARY_TOKEN")
    answer = walk("110")
    assert answer.status_code == 503 and "not set up" in answer.json()["detail"]
    assert graph["asked"] == []


def test_when_mapillary_fails_or_garbles_the_sequence_is_unavailable(graph):
    graph["down"] = True
    assert walk("110").status_code == 503
    graph["down"], graph["garbled"] = False, True
    assert walk("110").status_code == 503


def test_a_repeat_is_not_asked_again_and_a_moved_window_asks_only_for_the_new_photos(graph):
    first = walk("110", around=3).json()
    asked = len(graph["asked"])
    assert asked == 2 + 7                                 # the photo's sequence, the sequence's photos, one per photo
    assert walk("110", around=3).json() == first
    assert len(graph["asked"]) == asked
    walk("111", around=3)
    assert graph["asked"][asked:] == [("111", {"fields": "sequence"}), ("114", {"fields": street_photos.DETAIL_FIELDS})]


def test_with_a_facing_a_flat_photo_that_looks_at_the_sight_is_preferred():
    away, toward = image("away", 10), image("toward", 15)
    away["compass_angle"], toward["compass_angle"] = 270.0, 85.0        # the sight is to the east (90)
    assert street_photos.pick([away, toward], 42.35, -71.10)["id"] == "away"                  # no facing: the nearer one
    assert street_photos.pick([away, toward], 42.35, -71.10, facing=90.0)["id"] == "toward"


def test_a_panorama_chosen_without_a_facing_is_still_chosen_with_one():
    pano, flat = image("pano", 25, pano=True), image("flat", 6)
    flat["compass_angle"] = 90.0                                        # squarely at the sight: the most a flat photo gets
    assert street_photos.pick([pano, flat], 42.35, -71.10)["id"] == "pano"
    assert street_photos.pick([pano, flat], 42.35, -71.10, facing=90.0)["id"] == "pano"
    assert street_photos.FACING_BONUS_M <= street_photos.PANO_FACING_M - street_photos.PANO_BONUS_M


def test_places_with_a_facing_are_asked_through_the_api(monkeypatch):
    seen = []
    monkeypatch.setattr(street_photos, "find_all", lambda places: seen.extend(places) or [None] * len(places))
    answer = client.post("/street-photos", json={"places": [{"lat": 42.35, "lon": -71.1, "facing": 90}, {"lat": 42.36, "lon": -71.1}]})
    assert answer.status_code == 200 and seen == [(42.35, -71.1, 90.0), (42.36, -71.1, None)]
