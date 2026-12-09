"""System test: the app as a user meets it, through the real frontend container and the real API container.

Runs against docker-compose.ci.yml (no keys, no cloud: the keyword wish reader and the Boston test area):
    docker compose -f docker-compose.ci.yml up --build --detach --wait
    python -m pytest tests/system
On GitHub: .github/workflows/system-test.yml. Uses only the standard library and pytest.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.request

APP = os.environ.get("APP_URL", "http://localhost:3000")
PROJECT = os.environ.get("FIREBASE_PROJECT_ID", "organic-victory-508017-v9")
# A 1.6 km ride in the Boston test area whose cells all have precomputed scores, so no Model Service is needed
RIDE = {"origin": {"lat": 42.3685, "lon": -71.0932}, "destination": {"lat": 42.3636, "lon": -71.1050},
        "text": "quiet shady streets", "region_id": "city_ma_boston_big"}


def guest_token():
    """A sign-in token the way Firebase's Auth emulator makes them: unsigned. The API accepts it only because
    docker-compose.ci.yml runs it in emulator mode (FIREBASE_AUTH_EMULATOR_HOST), so no real account is needed."""
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    now = int(time.time())
    claims = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": "system-test",
              "iat": now, "auth_time": now, "exp": now + 3600}
    return f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}."


def call(path, body=None, signed_in=True):
    """(status, text) of a GET, or of a POST with this JSON body, sent to the frontend as the browser would."""
    headers = {"Content-Type": "application/json"}
    if signed_in:
        headers["Authorization"] = f"Bearer {guest_token()}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(APP + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def test_home_page_opens():
    status, page = call("/", signed_in=False)
    assert status == 200 and "<html" in page


def test_the_frontend_reaches_the_api():
    status, text = call("/api/regions")
    assert status == 200
    assert [r["region_id"] for r in json.loads(text)["regions"]] == ["city_ma_boston_big"]


def test_a_route_streams_events_then_one_result():
    status, text = call("/api/route/stream", RIDE)
    assert status == 200
    events = [json.loads(line) for line in text.splitlines() if line]
    types = [e["type"] for e in events]
    assert "error" not in types and types.count("result") == 1 and types[-1] == "result"
    assert "cells" in types                                   # the map is coloured before the routes arrive
    routes = {r["kind"]: r for r in events[-1]["routes"]}
    assert set(routes) == {"shortest", "efficient", "balanced", "preferred"}
    assert all(len(r["geometry"]["coordinates"]) >= 2 for r in routes.values())
    assert routes["preferred"]["distance_m"] >= routes["shortest"]["distance_m"]


def test_a_ride_through_a_stop_and_a_loop_are_planned():
    """Stops and loops go through the frontend's proxy to the API unchanged (the plan: the shortest route, no scoring)."""
    start, end, region = RIDE["origin"], RIDE["destination"], "city_ma_boston_big"
    stop = {"lat": 42.3660, "lon": -71.1000}
    status, text = call("/api/route/plan", {"origin": start, "destination": end, "via": [stop], "region_id": region})
    assert status == 200
    through = json.loads(text)["shortest"]
    status, text = call("/api/route/plan", {"origin": start, "destination": end, "region_id": region})
    assert status == 200 and through["distance_m"] > json.loads(text)["shortest"]["distance_m"]     # it goes by the stop
    status, text = call("/api/route/plan", {"origin": start, "loop_m": 6000, "region_id": region})
    assert status == 200
    loop = json.loads(text)["shortest"]
    coordinates = loop["geometry"]["coordinates"]
    assert coordinates[0] == coordinates[-1] and 4500 <= loop["distance_m"] <= 7500       # a loop of about the length asked for


def test_a_loop_that_cannot_be_made_says_why():
    status, text = call("/api/route/plan", {"origin": RIDE["origin"], "loop_m": 60000, "region_id": "city_ma_boston_big"})
    body = json.loads(text)
    assert status == 422 and body["code"] == "no_loop" and "km" in body["detail"]


def test_a_ride_outside_the_area_is_refused_before_streaming():
    status, text = call("/api/route/stream", {**RIDE, "origin": {"lat": 42.35, "lon": -70.0}})
    assert status == 422 and "detail" in json.loads(text)


def test_signing_in_is_required():
    assert call("/api/route/stream", RIDE, signed_in=False)[0] == 401
    assert call("/api/advisor/chat", {}, signed_in=False)[0] == 401
