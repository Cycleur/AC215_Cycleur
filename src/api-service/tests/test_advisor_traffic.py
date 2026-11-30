"""Live traffic: TomTom and the model are faked. The test route runs due east for about 1.6 km."""
import json
import logging
import re

import httpx
import pytest

from api.advisor import loop, persistence
from api.advisor.model import Call, Reply
from api.advisor.schemas import MAX_FULL_POINTS, ChatRequest
from api.advisor.tools import ToolContext, elevation, sunset, tomtom, traffic, weather
from api import ride_store as store
from tests.test_advisor import Scripted, body, wants
from test_advisor_persistence import UID, request as saved_request, seed
from test_rides import database  # noqa: F401  (the Firestore fake)
from tests.test_advisor_ride import forecast, heights

LAT, WEST, EAST = 42.36, -71.10, -71.08
ROUTE = [[WEST, LAT], [EAST, LAT]]
KEY = "secret-key-123"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """A key in the developer's shell must not send tests to the real service."""
    monkeypatch.setenv("TOMTOM_API_KEY", KEY)
    monkeypatch.delenv("SUNSETHUE_API_KEY", raising=False)
    tomtom.fetch.cache_clear()


def request():
    data = body()
    data["route"]["full_geometry"] = ROUTE
    return ChatRequest(**data)


def segment(west, east, current=40, free=40, lat=LAT, frc="FRC3", closed=False, confidence=0.9):
    return {"frc": frc, "currentSpeed": current, "freeFlowSpeed": free, "confidence": confidence, "roadClosure": closed,
            "coordinates": {"coordinate": [{"latitude": lat, "longitude": west}, {"latitude": lat, "longitude": east}]}}


def incident(category, coordinates, kind="LineString", numbers=(), start="A St", end="B St"):
    return {"geometry": {"type": kind, "coordinates": coordinates},
            "properties": {"iconCategory": category, "roadNumbers": list(numbers), "from": start, "to": end,
                           "events": [{"description": "Something"}]}}


def service(monkeypatch, flow=lambda lat, lon: None, found=(), flow_status=200, incident_status=200):
    """A fake TomTom. flow(lat, lon) gives the segment near a point, or None for "no road there". Returns the requests."""
    sent = []
    others = tomtom.httpx.get      # httpx is shared: calls to other services go to whatever was there before

    def get(url, timeout, params, headers=None):
        if url not in (tomtom.FLOW_URL, tomtom.INCIDENTS_URL):
            return others(url, timeout=timeout, params=params)
        sent.append({"url": url, "params": params, "headers": headers})
        wanted = httpx.Request("GET", url, params=params)
        if url == tomtom.INCIDENTS_URL:
            return httpx.Response(incident_status, json={"incidents": list(found)}, request=wanted)
        if flow_status != 200:
            return httpx.Response(flow_status, text="nope", request=wanted)
        data = flow(*(float(v) for v in params["point"].split(",")))
        if data is None:
            return httpx.Response(400, json={"error": "Point too far from nearest existing segment."}, request=wanted)
        return httpx.Response(200, json={"flowSegmentData": data}, request=wanted)

    monkeypatch.setattr(tomtom.httpx, "get", get)
    return sent


def check():
    return traffic.tool.run({}, ToolContext(request(), 0))


def facts(result):
    return dict(result.scores)


def test_without_a_key_nothing_is_sent(monkeypatch):
    sent = service(monkeypatch)
    monkeypatch.delenv("TOMTOM_API_KEY")
    result = check()
    assert not result.ok and result.data["error"]["code"] == "not_configured" and sent == []


def test_asks_right_of_the_direction_of_travel_and_sends_the_key_safely(monkeypatch):
    sent = service(monkeypatch)
    check()
    points = [r for r in sent if r["url"] == tomtom.FLOW_URL]
    assert traffic.MIN_SAMPLES <= len(points) <= traffic.MAX_SAMPLES
    lats = [float(r["params"]["point"].split(",")[0]) for r in points]
    assert all(lat < LAT for lat in lats)                                  # heading east, the right-hand side is south
    reports = next(r for r in sent if r["url"] == tomtom.INCIDENTS_URL)
    assert reports["headers"]["TomTom-Api-Key"] == KEY and "key" not in reports["params"]


def test_slow_stretch_and_the_part_without_data(monkeypatch):
    middle = (WEST + EAST) / 2
    service(monkeypatch, flow=lambda lat, lon: segment(WEST, middle, current=10, free=40) if lon < middle else None)
    result = check()
    assert result.ok
    known, unknown = map(int, re.findall(r"(\d+)%", facts(result)["Traffic speed data"]))
    assert 48 <= known <= 53 and known + unknown == 100 and "unknown for the other" in facts(result)["Traffic speed data"]
    assert f"unknown for {unknown}%" in result.summary
    assert facts(result)["Slow traffic"] == "0.8 km in all; the longest stretch from 0.0 km to 0.8 km after the start"
    assert facts(result)["Incident reports"] == "none along the route"
    assert "0.8 km slow" in result.summary and len(result.summary) <= 160


@pytest.mark.parametrize("road", [
    segment(WEST, EAST, current=1, frc="FRC0"),                 # a motorway above or beside the route
    segment(WEST, EAST, current=1, confidence=0.1),             # TomTom is not sure
    segment(WEST, EAST, current=1, lat=LAT + 0.001),            # a road 110 m away
])
def test_roads_that_are_not_the_riders_are_unknown_not_clear(monkeypatch, road):
    service(monkeypatch, flow=lambda lat, lon: road)
    result = check()
    assert facts(result)["Traffic speed data"] == "none for this route: unknown" and "Slow traffic" not in facts(result)


def test_only_incidents_along_the_route_are_reported(monkeypatch):
    along = [[-71.095, LAT], [-71.090, LAT]]
    crossing = [[-71.092, LAT - 0.002], [-71.092, LAT + 0.002]]
    service(monkeypatch, flow=lambda lat, lon: segment(WEST, EAST), found=[
        incident("jam", along, start="Jam Rd", end="End"),
        incident("jam", crossing, start="Cross St"),
        incident("jam", along, numbers=["I-90"], start="Turnpike"),
        incident("fog", along, start="Foggy Way"),
        incident("roadWorks", [-71.085, LAT], kind="Point", start="Works Ave", end=""),
        incident("roadClosed", [[-71.099, LAT], [-71.098, LAT]], start="Closed Ln", end="End"),
    ])
    result = check()
    reports = [value for name, value in result.scores if name.startswith("Report ")]
    assert [r.split(" about")[0] for r in reports] == ["Road closed", "Road works", "Traffic jam"]
    assert "Jam Rd to End" in reports[2] and "Cross St" not in str(result.data) and "Turnpike" not in str(result.data)
    assert facts(result)["Slow traffic"] == "none seen where there is data"


def test_a_failed_incident_request_is_not_no_incidents(monkeypatch):
    service(monkeypatch, flow=lambda lat, lon: segment(WEST, EAST), incident_status=500)
    result = check()
    assert result.ok and facts(result)["Incident reports"] == "could not be checked"


def test_failed_speed_requests_are_not_clear_traffic(monkeypatch):
    service(monkeypatch, flow_status=429)
    result = check()
    assert result.ok and facts(result)["Traffic speeds"] == "could not be checked" and "Slow traffic" not in facts(result)


def test_everything_failing_is_unavailable_and_the_key_is_not_logged(monkeypatch, capsys):
    service(monkeypatch, flow_status=403, incident_status=403)
    result = check()
    logged = capsys.readouterr().out
    assert not result.ok and result.data["error"]["code"] == "traffic_unavailable"
    assert '"status_code": 403' in logged and KEY not in logged and "api.tomtom.com" not in logged


def test_httpx_request_lines_hide_the_key(caplog):
    with caplog.at_level(logging.INFO, logger="httpx"):
        logging.getLogger("httpx").info('HTTP Request: %s %s "%s"', "GET",
                                        httpx.URL(tomtom.FLOW_URL, params={"key": KEY, "point": "1,2"}), "200 OK")
    assert "key=***" in caplog.text and KEY not in caplog.text


def test_a_repeated_question_uses_the_cache(monkeypatch):
    sent = service(monkeypatch, flow=lambda lat, lon: segment(WEST, EAST))
    monkeypatch.setattr(tomtom, "now_bucket", lambda: 1)
    check()
    first = len(sent)
    check()
    assert len(sent) == first


# ---------- in the agent loop ----------

TOOLS = [weather.tool, sunset.tool, elevation.tool, traffic.tool]
ADVICE = {"summary": "Fine. Traffic now: nothing slow.", "weather": "Mild.", "sunset": "Light enough.", "elevation": "Flat."}


def advise(monkeypatch, calls):
    forecast(monkeypatch)
    heights(monkeypatch)
    sent = service(monkeypatch, flow=lambda lat, lon: segment(WEST, EAST, current=10))
    model, events = Scripted(calls, Reply(text=json.dumps(ADVICE))), []
    answer = loop.run(request(), model, TOOLS, events.append)
    asked = model.seen[-1]["contents"][-1].parts[-1].text
    assert [r["status"] for r in answer["recommendations"]] == ["ok", "ok", "ok"]
    return answer, events, sent, asked


def test_ride_advice_also_checks_the_traffic(monkeypatch):
    answer, events, sent, asked = advise(monkeypatch, wants("get_weather", "get_sunset"))
    assert sent and "traffic" in {e["key"] for e in events}
    assert '"traffic": {"status": "ok"' in asked and "right now" in asked
    assert [r["topic"] for r in answer["recommendations"]] == ["weather", "sunset", "elevation"]
    assert "tomtom-traffic" in [s["chunk_id"] for s in answer["sources"]]


def test_advice_for_a_much_later_ride_leaves_traffic_out(monkeypatch):
    calls = wants("get_weather", "get_sunset")
    calls.calls = [Call(c.name, {"start_in_minutes": 180}, c.id) for c in calls.calls]
    _, _, sent, asked = advise(monkeypatch, calls)
    assert sent == [] and '"traffic"' not in asked


def test_traffic_is_not_asked_twice(monkeypatch):
    _, events, _, asked = advise(monkeypatch, wants("get_weather", "get_sunset", "get_traffic"))
    assert [e["live"] for e in events if e["key"] == "traffic"] == [True, False] and '"traffic": {"status": "ok"' in asked


def test_saved_routes_keep_their_own_shape():
    line = [[WEST + i * 1e-6, LAT] for i in range(MAX_FULL_POINTS * 2 + 3)]
    kept = persistence.thin(line)
    assert len(kept) <= MAX_FULL_POINTS and kept[0] == line[0] and kept[-1] == line[-1]
    assert persistence.thin(ROUTE) == ROUTE


# ---------- the route colours for the map ----------

def spans(result):
    return [name for _, _, name in result.overlay["spans"]]


def test_the_map_gets_the_route_cut_by_status(monkeypatch):
    third = (EAST - WEST) / 3
    service(monkeypatch, flow=lambda lat, lon: (segment(WEST, WEST + third, current=10) if lon < WEST + third else
                                                segment(WEST + third, WEST + 2 * third) if lon < WEST + 2 * third else None))
    result = check()
    assert result.overlay["route_kind"] == request().route.selected and len(result.overlay["checked_at"]) == 5
    assert spans(result) == ["slow", "ok", "unknown"]
    cuts = result.overlay["spans"]
    assert cuts[0][0] == 0 and cuts[-1][1] == 1 and all(a[1] == b[0] for a, b in zip(cuts, cuts[1:]))   # no gaps
    assert abs(cuts[0][1] - 1 / 3) < 0.03 and abs(cuts[1][1] - 2 / 3) < 0.03


def test_reported_jams_and_closures_are_coloured_too(monkeypatch):
    service(monkeypatch, flow=lambda lat, lon: segment(WEST, EAST), found=[
        incident("jam", [[-71.095, LAT], [-71.093, LAT]], start="Jam Rd"),
        incident("roadClosed", [[-71.086, LAT], [-71.084, LAT]], start="Closed Ln"),
        incident("roadWorks", [[-71.091, LAT], [-71.089, LAT]], start="Works Ave"),      # in the text only
    ])
    assert spans(check()) == ["ok", "slow", "ok", "closed", "ok"]


def test_nothing_known_means_nothing_to_colour(monkeypatch):
    service(monkeypatch)
    assert check().overlay is None


def test_the_answer_carries_the_colours_but_they_are_not_saved(monkeypatch):
    answer, *_ = advise(monkeypatch, wants("get_weather", "get_sunset"))
    assert [name for _, _, name in answer["traffic"]["spans"]] == ["slow"]


def test_saved_conversations_hold_no_old_traffic(database):
    seed()
    turn = persistence.begin(UID, saved_request())
    sent = persistence.complete(turn, {"text": "Busy.", "traffic": {"route_kind": "preferred", "checked_at": "17:00",
                                                                    "spans": [[0, 1, "slow"]]}}, [], 1)
    assert sent["traffic"]["spans"] == [[0, 1, "slow"]]
    assert all("traffic" not in message for message in store.get_ride(UID, "ride-1")["messages"])
