"""Weather, sunset, elevation and the three recommendations: external services and the model are faked."""
import io
import json
import math
import re
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest
from PIL import Image

from google.genai import types

from api.advisor import briefing, loop
from api.advisor.model import MockModel, Reply
from api.advisor.schemas import ChatRequest
from api.advisor.tools import ToolContext, ToolResult, elevation, ride, sunset, sunsethue, weather
from tests.test_advisor import Scripted, body, wants

BOSTON = ZoneInfo("America/New_York")
TOOLS = [weather.tool, sunset.tool, elevation.tool]


def context():
    return ToolContext(ChatRequest(**body()), 0)


@pytest.fixture(autouse=True)
def no_sunsethue(monkeypatch):
    """A key in the developer's shell must not send tests to the real service."""
    monkeypatch.delenv("SUNSETHUE_API_KEY", raising=False)
    sunsethue._cache.clear()


def sunset_api(monkeypatch, status=200, model_data=True, fail_sunrise=False):
    """A fake Sunsethue in the shape of its documented answers. Returns the requests it received."""
    sent = []

    def get(url, params, headers, timeout):
        sent.append({"url": url, "params": params, "headers": headers})
        code = 500 if fail_sunrise and params["type"] == "sunrise" else status
        data = {"type": params["type"], "model_data": False, "time": "2026-11-27T11:50:00.000Z"}
        if params["type"] == "sunset":
            data = {"type": "sunset", "model_data": model_data, "time": "2026-11-27T21:15:00.000Z",
                    "magics": {"golden_hour": ["2026-11-27T20:31:00.000Z", "2026-11-27T21:30:00.000Z"],
                               "blue_hour": ["2026-11-27T21:36:00.000Z", "2026-11-27T21:48:00.000Z"]}}
            if model_data:
                data.update(quality=0.45, cloud_cover=0.32, quality_text="Good")
        return httpx.Response(code, json={"data": data, "next_expected_update": None}, request=httpx.Request("GET", url))

    monkeypatch.setenv("SUNSETHUE_API_KEY", "test-key-123")
    monkeypatch.setattr(sunsethue.httpx, "get", get)
    return sent


def forecast(monkeypatch, status=200, missing=False):
    sent = []

    def get(url, timeout, params):
        sent.append(params)
        times = [f"2026-11-27T{h:02d}:00" for h in range(24)]
        hourly = {"time": times, "temperature_2m": [h / 2 for h in range(24)], "apparent_temperature": [h / 2 - 3 for h in range(24)],
                  "precipitation_probability": [2] * 24, "precipitation": [0.0] * 24, "wind_speed_10m": [18.3] * 24,
                  "wind_gusts_10m": [49.0] * 24, "weather_code": [0] * 24}
        if missing:
            hourly["temperature_2m"] = [None] * 24
        return httpx.Response(status, json={"hourly": hourly}, request=httpx.Request("GET", url))

    monkeypatch.setattr(weather.httpx, "get", get)
    return sent


def heights(monkeypatch, values=None, boom=False):
    def fetch(points):
        if boom:
            raise httpx.ConnectTimeout("slow")
        return (values if values is not None else [min(i, 6) * 5.0 for i in range(len(points))]), "tiles"

    monkeypatch.setattr(elevation, "fetch", fetch)


def test_ride_window_uses_the_routes_time_zone_and_an_assumed_speed():
    start, end = ride.window({"start_in_minutes": 60}, context())
    assert (f"{start:%H:%M}", f"{end:%H:%M}") == ("16:10", "16:43")        # 8.2 km at 15 km/h is 33 minutes
    assert f"{ride.window({'start_in_minutes': 'soon'}, context())[0]:%H:%M}" == "15:10"


def test_a_clock_start_time_is_worked_out_by_the_app_not_the_model():
    now = ride.local_time(context().request)                                # 15:10 in Boston
    wait = lambda **args: ride.wait_minutes(args, now)
    assert wait(start_at="16:30") == wait(start_at="4:30 pm") == wait(start_at="4:30pm") == 80
    assert wait(start_at="15:00") == 0                                     # just gone: now, not tomorrow
    assert wait(start_at="09:00") == 17 * 60 + 50                           # tomorrow morning
    assert wait(start_at="soon", start_in_minutes=60) == 60 and wait(start_at="25:00") == 0
    assert ride.window({"start_at": "16:10"}, context()) == ride.window({"start_in_minutes": 60}, context())


def test_a_note_that_only_repeats_its_own_words_is_shown_as_plain_text():
    from api.advisor import context as advisor_context
    text = 'Dry but [3 to 5 °C, feels like 0 °C](# "3 to 5 °C, feels like 0 °C"), with [a breeze](# "8 km/h").'
    assert advisor_context.tidy(text) == 'Dry but 3 to 5 °C, feels like 0 °C, with [a breeze](# "8 km/h").'


def test_weather_covers_the_hours_of_the_ride_and_sends_a_rough_position(monkeypatch):
    sent = forecast(monkeypatch)
    result = weather.tool.run({}, context())                              # 15:10 to 15:43: the hours 15 and 16
    assert dict(result.scores)["Temperature"] == "8 °C" and dict(result.scores)["Ride time"] == "15:10 to 15:43"
    assert dict(result.scores)["Sky"] == "clear" and result.sources[0]["metadata"]["source_id"] == "open-meteo"
    assert sent[0]["latitude"] == round(sent[0]["latitude"], 2) and sent[0]["timezone"] == "America/New_York"


@pytest.mark.parametrize("how,code", [(dict(status=500), "weather_unavailable"), (dict(missing=True), "out_of_range")])
def test_weather_failures(monkeypatch, how, code):
    forecast(monkeypatch, **how)
    result = weather.tool.run({}, context())
    assert not result.ok and result.data["error"]["code"] == code


@pytest.mark.parametrize("day,expected", [(date(2026, 11, 27), "16:14"), (date(2026, 6, 21), "20:25")])
def test_sunset_matches_published_times(day, expected):
    moment = sunset.sun_time(day, 42.355, -71.08, sunset.SUNSET, BOSTON)
    hour, minute = map(int, expected.split(":"))
    assert moment.date() == day and abs(moment.hour * 60 + moment.minute - hour * 60 - minute) <= 1


def test_sunset_says_how_much_daylight_is_left():
    facts = dict(sunset.tool.run({}, context()).scores)
    assert facts["Sunset"] == "16:14" and facts["Sun sets after the ride ends by"] == "31 min"
    late = dict(sunset.tool.run({"start_in_minutes": 120}, context()).scores)
    assert late["Ride ends after sunset by"] == "89 min" and late["Riding in the dark"] == "all of it"


def test_sunset_says_how_much_of_the_ride_is_in_the_dark():
    facts = dict(sunset.tool.run({"start_in_minutes": 75}, context()).scores)     # sets off after sunset, before dark
    ends = datetime.strptime(facts["Ride time"].split(" to ")[1], "%H:%M")
    dark = datetime.strptime(facts["Dark by"], "%H:%M")
    assert ends > dark and facts["Riding in the dark"] == f"the last {round((ends - dark).total_seconds() / 60)} min"


def test_a_ride_before_dawn_is_not_called_daylight():
    early = ChatRequest(**body(client={"now": "2026-11-27T03:30:00-05:00", "tz": "America/New_York"}))
    result = sunset.tool.run({}, ToolContext(early, 0))
    facts = dict(result.scores)
    assert facts["Sunrise"] in ("06:48", "06:49") and "Sun sets after the ride ends by" not in facts
    assert int(facts["Ride starts before sunrise by"].split()[0]) in (198, 199) and "before sunrise" in result.summary


def test_without_a_key_nothing_is_sent_and_no_quality_is_claimed(monkeypatch):
    monkeypatch.setattr(sunsethue.httpx, "get", lambda *a, **k: pytest.fail("no request without a key"))
    result = sunset.tool.run({}, context())
    assert "Sunset quality" not in dict(result.scores) and not result.sources and not result.note
    assert "do not guess" in result.data["note"]


def test_sunset_forecast_comes_first_and_the_key_stays_in_the_header(monkeypatch):
    sent = sunset_api(monkeypatch)
    result = sunset.tool.run({}, context())
    facts = dict(result.scores)
    assert facts["Sunset"] == "16:15" and facts["Sunrise"] == "06:50"           # the service's times, in Boston time
    assert facts["Golden hour"] == "15:31 to 16:30" and facts["Blue hour"] == "16:36 to 16:48"
    assert facts["Sunset quality"] == "good (45%)" and facts["Cloud cover at sunset"] == "32%"
    assert facts["Dark by"] and "good (45%)" in result.summary and "note" not in result.data
    assert result.sources[0]["metadata"]["source_id"] == "sunsethue"
    assert [r["params"]["forecast"] for r in sent] == ["true", "false"]         # 5 credits, then 1
    assert all(r["headers"] == {"x-api-key": "test-key-123"} and "test-key-123" not in str(r["params"]) + r["url"] for r in sent)
    assert sent[0]["params"]["latitude"] == round(sent[0]["params"]["latitude"], 2)


@pytest.mark.parametrize("wait, expected", [
    (0, "yes, from 15:31 to 15:43"),                   # rides 15:10 to 15:43, golden hour 15:31 to 16:30
    (120, "no, it is over before the ride starts"),
    (-1, "no, the ride ends 18 min before it starts"),  # set off at 14:40: ends 15:13
])
def test_the_program_says_whether_the_ride_meets_the_golden_hour(monkeypatch, wait, expected):
    sunset_api(monkeypatch)
    changes = {"client": {"now": "2026-11-27T14:40:00-05:00", "tz": "America/New_York"}} if wait < 0 else {}
    result = sunset.tool.run({"start_in_minutes": max(wait, 0)}, ToolContext(ChatRequest(**body(**changes)), 0))
    assert dict(result.scores)["Ride during golden hour"] == expected


def test_the_page_shows_fewer_sunset_facts_than_the_model_gets(monkeypatch):
    sunset_api(monkeypatch)
    result = sunset.tool.run({}, context())
    page, model = dict(result.display), result.data["daylight"]
    assert {"Blue hour", "Cloud cover at sunset", "Ride during golden hour", "Sunrise"} <= set(model) - set(page)
    assert {"Sunset", "Dark by", "Golden hour", "Sunset quality", "Ride time"} <= set(page)


def test_a_golden_hour_hours_away_is_just_no(monkeypatch):
    sunset_api(monkeypatch)
    early = ChatRequest(**body(client={"now": "2026-11-27T03:30:00-05:00", "tz": "America/New_York"}))
    result = sunset.tool.run({}, ToolContext(early, 0))
    assert result.data["daylight"]["Ride during golden hour"] == "no" and "Sunrise" in dict(result.display)


def test_sunset_forecast_is_cached(monkeypatch):
    sent = sunset_api(monkeypatch)
    sunset.tool.run({}, context())
    sunset.tool.run({}, context())
    assert len(sent) == 2


@pytest.mark.parametrize("status", [400, 500])       # 400 is also "Exceeded daily quota"
def test_sunset_falls_back_to_computed_times(monkeypatch, capsys, status):
    sunset_api(monkeypatch, status=status)
    result = sunset.tool.run({}, context())
    facts = dict(result.scores)
    assert result.ok and facts["Sunset"] == "16:14" and "Golden hour from" in facts and "Sunset quality" not in facts
    assert not result.sources and "unavailable" in result.note
    logged = capsys.readouterr().out
    assert f'"status_code": {status}' in logged and "test-key-123" not in logged


def test_sunset_without_a_forecast_for_that_day_claims_no_quality(monkeypatch):
    sunset_api(monkeypatch, model_data=False)
    result = sunset.tool.run({}, context())
    assert dict(result.scores)["Sunset"] == "16:15" and "Sunset quality" not in dict(result.scores)
    assert "do not guess" in result.data["note"]


def test_a_failed_sunrise_call_keeps_the_sunset_forecast(monkeypatch):
    sunset_api(monkeypatch, fail_sunrise=True)
    facts = dict(sunset.tool.run({}, context()).scores)
    assert facts["Sunset quality"] == "good (45%)" and facts["Sunrise"] in ("06:48", "06:49")


def line(n=21):
    return [(-71.06 - i * 0.0012, 42.36) for i in range(n)]       # a point about every 100 m


def test_elevation_ignores_jitter_and_single_spikes():
    flat = [5.0, 5.8, 4.9, 5.6, 19.0, 5.1, 5.9, 5.0, 5.7, 4.8, 5.5, 5.0, 5.6, 5.1, 5.4, 5.0, 5.3, 5.1, 5.2, 5.0, 5.1]
    result = elevation.analyse(line(), flat)
    assert result["climb_m"] < 2 and result["descent_m"] < 2


def test_elevation_measures_a_hill():
    hill = [3.0] * 5 + [3 + 5 * i for i in range(1, 6)] + [28.0] * 6 + [28 - 5 * i for i in range(1, 6)]
    result = elevation.analyse(line(), hill)
    assert 22 <= result["climb_m"] <= 28 and 22 <= result["descent_m"] <= 28
    assert 4 <= result["steepest_pct"] <= 6 and 0.3 <= result["steepest_at_km"] <= 0.9


def test_elevation_in_words():
    # the Best match route of the demo ride: 28 m of climb over 9.2 km, steepest 6% about 8 km after the start
    flat_ride = {"climb_m": 28, "steepest_pct": 6.2, "steepest_at_km": 8.0, "length_km": 9.2}
    assert elevation.in_words(flat_ride) == {"Overall": "almost flat", "Steepest": "a short steep bit later on"}
    level = {"climb_m": 3, "steepest_pct": 1.0, "steepest_at_km": 0.0, "length_km": 5.0}
    assert elevation.in_words(level) == {"Overall": "almost flat"}
    hills = {"climb_m": 150, "steepest_pct": 11, "steepest_at_km": 0.2, "length_km": 6.0}
    assert elevation.in_words(hills) == {"Overall": "very hilly", "Steepest": "a steep climb right at the start"}


def test_weather_in_words():
    afternoon = datetime(2026, 12, 10, 14, 0)
    values = {"apparent_temperature": [3, 4], "wind_speed_10m": [8, 9], "wind_gusts_10m": [14, 12],
              "precipitation_probability": [3, 2]}
    assert weather.in_words(afternoon, values) == {"When": "in the early afternoon", "Feels": "cold",
                                                   "Wind": "a light breeze", "Rain": "rain unlikely"}
    stormy = {**values, "apparent_temperature": [22, 24], "wind_speed_10m": [35], "wind_gusts_10m": [60],
              "precipitation_probability": [80]}
    assert weather.in_words(afternoon.replace(hour=18), stormy) == {
        "When": "in the early evening", "Feels": "warm", "Wind": "windy, with strong gusts", "Rain": "rain very likely"}


def test_weather_words_do_not_undersell_gusts_or_oversell_frost():
    morning = datetime(2026, 12, 12, 9, 30)
    values = {"temperature_2m": [3, 5], "apparent_temperature": [-1, 0], "wind_speed_10m": [13, 16],
              "wind_gusts_10m": [30, 36], "precipitation_probability": [1]}
    words = weather.in_words(morning, values)
    assert words["Wind"] == "a light breeze, gusty at times"          # not just "a light breeze" with 36 km/h gusts
    assert words["Feels"] == "very cold"                               # feels below zero, but the air is 3 to 5 °C
    assert weather.in_words(morning, {**values, "temperature_2m": [-2, 0]})["Feels"] == "freezing"


@pytest.mark.parametrize("seconds, calls", [(0.4, 2), (10.0, 1)])
def test_the_usgs_service_is_retried_only_when_its_error_came_back_quickly(monkeypatch, seconds, calls):
    sent, clock = [], [0.0]

    def post(url, **kwargs):
        sent.append(kwargs["timeout"])
        clock[0] += seconds
        status = 502 if len(sent) == 1 else 200
        samples = {"samples": [{"locationId": i, "value": "4.5"} for i in range(3)]}
        return httpx.Response(status, json=samples, request=httpx.Request("POST", url))

    monkeypatch.setattr(elevation.httpx, "post", post)
    monkeypatch.setattr(elevation.time, "monotonic", lambda: clock[0])
    points = ((-71.06, 42.36), (-71.07, 42.36), (-71.08, 42.36))
    if calls == 2:
        assert elevation.usgs(points) == [4.5, 4.5, 4.5]
    else:
        with pytest.raises(httpx.HTTPStatusError):
            elevation.usgs(points)
    assert len(sent) == calls


# Terrain tiles: a fake tile server whose heights rise 1 m every 32 pixels eastward, from the west edge of tile EAST
EAST, NORTH = 4959, 6060        # z14 tiles over Boston


def terrarium_png(heights) -> bytes:
    value = np.asarray(heights, dtype=np.float64) + 32768
    rgb = np.stack([value // 256, np.floor(value) % 256, np.round((value - np.floor(value)) * 256)], axis=-1)
    out = io.BytesIO()
    Image.fromarray(rgb.astype(np.uint8), "RGB").save(out, format="PNG")
    return out.getvalue()


def tile_server(monkeypatch, height=lambda gx: 50 + (gx - EAST * 256) / 32, status=200, delay=0.0):
    asked = []

    def get(url, timeout):
        z, x, y = (int(v) for v in re.search(r"/(\d+)/(\d+)/(\d+)\.png$", url).groups())
        asked.append((z, x, y))
        time.sleep(delay)
        columns = np.arange(256) + x * 256
        png = terrarium_png(np.tile([height(gx) for gx in columns], (256, 1)))
        return httpx.Response(status, content=png if status == 200 else b"", request=httpx.Request("GET", url))

    monkeypatch.setattr(elevation.httpx, "get", get)
    elevation._tile.cache_clear()
    elevation.fetch.cache_clear()
    return asked


def at_pixel(gx, gy):
    """The (lon, lat) at the centre-relative global pixel position (gx, gy) of zoom 14."""
    scale = 2 ** 14 * 256
    return (gx + 0.5) / scale * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (gy + 0.5) / scale))))


def usgs_answers(monkeypatch, value="4.5"):
    def post(url, timeout, data):
        count = len(json.loads(data["geometry"])["points"])
        samples = {"samples": [{"locationId": i, "value": value} for i in range(count)]}
        return httpx.Response(200, json=samples, request=httpx.Request("POST", url))

    monkeypatch.setattr(elevation.httpx, "post", post)


def test_terrain_tiles_are_read_and_interpolated_across_tile_edges(monkeypatch):
    asked = tile_server(monkeypatch)
    usgs_answers(monkeypatch, value="999")             # must not be asked
    row = NORTH * 256 + 100
    xs = [EAST * 256 + 10.25, EAST * 256 + 255.75, EAST * 256 + 256.5, EAST * 256 + 400]
    heights, origin = elevation.fetch(tuple(at_pixel(x, row) for x in xs))
    assert origin == "tiles"
    assert heights == pytest.approx([50 + (x - EAST * 256) / 32 for x in xs], abs=0.01)
    assert {(x, y) for _, x, y in asked} == {(EAST, NORTH), (EAST + 1, NORTH)} and {z for z, _, _ in asked} == {14}


def test_terrain_below_sea_level_counts_as_the_water_surface(monkeypatch):
    tile_server(monkeypatch, height=lambda gx: -108.0)  # the sea floor under the Golden Gate Bridge
    heights, _ = elevation.fetch(tuple(at_pixel(EAST * 256 + 30 + i, NORTH * 256 + 100) for i in range(3)))
    assert heights == [0.0, 0.0, 0.0]


@pytest.mark.parametrize("trouble", [{"status": 503}, {"delay": 0.3}])
def test_elevation_asks_the_usgs_service_when_the_tiles_fail_or_are_slow(monkeypatch, trouble):
    tile_server(monkeypatch, **trouble)
    monkeypatch.setattr(elevation, "TILES_BUDGET_S", 0.05)
    usgs_answers(monkeypatch)
    logged = []
    monkeypatch.setattr(elevation, "log_event", lambda event, *a, **k: logged.append((event, k)))
    heights, origin = elevation.fetch(tuple(at_pixel(EAST * 256 + 30 + i, NORTH * 256 + 100) for i in range(3)))
    assert (heights, origin) == ([4.5, 4.5, 4.5], "usgs")
    assert logged[0][0] == "advisor_tool_fallback" and logged[0][1]["tool"] == "get_elevation"
    elevation.fetch.cache_clear()


@pytest.mark.parametrize("tiles_work, credited", [(True, "terrain-tiles"), (False, "usgs-3dep")])
def test_the_answer_credits_the_elevation_data_it_used(monkeypatch, tiles_work, credited):
    tile_server(monkeypatch, status=200 if tiles_work else 503)
    usgs_answers(monkeypatch)
    result = elevation.tool.run({}, context())
    assert [s["metadata"]["source_id"] for s in result.sources] == [credited]
    elevation.fetch.cache_clear()


def test_elevation_needs_most_points(monkeypatch):
    heights(monkeypatch, values=[None] * 10 + [1.0, 2.0])
    assert elevation.tool.run({}, context()).data["error"]["code"] == "no_data"


def results(**broken):
    base = {"weather": ToolResult({}, "", scores=[["Temperature", "6 °C"], ["Wind", "18 km/h"]]),
            "sunset": ToolResult({}, "", scores=[["Sunset", "16:14"]]),
            "elevation": ToolResult({}, "", scores=[["Total climb", "38 m"]])}
    for topic in broken:
        base[topic] = ToolResult.failed("x", "down", "down")
    return base


@pytest.mark.parametrize("text, accepted", [
    ("It is -3 °C, dress warmly.", True), ("气温-3到-1度。", True), ("It is \u22123 °C.", True),
    ("It is 3 °C, mild.", False), ("气温1度。", False), ("Wind of -18 km/h.", False), ("About 17-18 km/h of wind.", False),
])
def test_the_number_check_keeps_the_minus_sign(text, accepted):
    allowed = briefing._allowed([["Temperature", "-3 to -1 °C"], ["Wind", "18 km/h"]])
    assert (not briefing._numbers(text) - allowed) is accepted


def test_a_range_written_with_a_hyphen_is_not_a_negative_number():
    assert briefing._numbers("6-7 °C, 15:10-15:43") == {"6", "7", "15:10", "15:43"}


def advice(**texts):
    values = {"summary": "Yes.", "weather": "It is 6 °C, wear gloves.", "sunset": "Sunset is 16:14.", "elevation": "Climbs 38 m."}
    values.update(texts)
    return Reply(text=json.dumps(values))


def compose(model, res):
    from google.genai import types
    contents = [types.Content(role="user", parts=[types.Part(text="ok to ride?")])]
    return briefing.compose(model, "system", contents, "ok to ride?", res, [["Route length", "8.2 km"]], 30)


ONE_WAY = [["One-way streets", "15 m of the route goes against one-way streets (the planner does not obey them)"]]


def test_the_one_way_warning_is_a_field_of_its_own_and_follows_the_summary():
    from google.genai import types
    contents = [types.Content(role="user", parts=[types.Part(text="ok to ride?")])]
    model = Scripted(advice(summary="Yes, go.", one_way="15 m goes against one-way streets: walk the bike there."))
    summary, _, _ = briefing.compose(model, "system", contents, "ok to ride?", results(), [], 30, street_facts=ONE_WAY)
    assert summary == "Yes, go. 15 m goes against one-way streets: walk the bike there."
    assert '"one_way"' in model.seen[0]["contents"][-1].parts[-1].text


def test_advice_that_leaves_out_the_one_way_warning_is_asked_again_then_given_one():
    from google.genai import types
    contents = [types.Content(role="user", parts=[types.Part(text="ok to ride?")])]
    model = Scripted(advice(summary="Yes, go."), advice(summary="Yes, go."))      # no "one_way" field, twice
    summary, _, _ = briefing.compose(model, "system", contents, "ok to ride?", results(), [], 30, street_facts=ONE_WAY)
    assert "rejected" in model.seen[1]["contents"][-1].parts[-1].text
    assert summary.endswith(briefing.ONE_WAY_FALLBACK)


def test_a_summary_that_already_warns_about_one_way_streets_is_not_warned_twice():
    from google.genai import types
    contents = [types.Content(role="user", parts=[types.Part(text="ok to ride?")])]
    model = Scripted(advice(summary="Yes, go, but walk the 15 m against one-way streets.",
                            one_way="15 m goes against one-way streets: walk the bike there."))
    summary, _, _ = briefing.compose(model, "system", contents, "ok to ride?", results(), [], 30, street_facts=ONE_WAY)
    assert summary == "Yes, go, but walk the 15 m against one-way streets."


def test_no_one_way_field_when_the_route_obeys_one_way_streets():
    from google.genai import types
    contents = [types.Content(role="user", parts=[types.Part(text="ok to ride?")])]
    model = Scripted(advice(summary="Yes, go."))
    none = [["One-way streets", "no part goes against a one-way street"]]
    summary, _, _ = briefing.compose(model, "system", contents, "ok to ride?", results(), [], 30, street_facts=none)
    assert summary == "Yes, go." and '"one_way"' not in model.seen[0]["contents"][-1].parts[-1].text


def test_three_recommendations_in_order_with_their_facts():
    summary, items, _ = compose(Scripted(advice(summary="Yes, all 8.2 km of it.")), results())
    assert summary.startswith("Yes") and [i["topic"] for i in items] == ["weather", "sunset", "elevation"]
    assert all(i["status"] == "ok" and i["facts"] for i in items)


def test_advice_is_given_the_figures_in_words_where_a_tool_has_them():
    res = results()
    res["weather"].words = {"Temperature": "cold", "Wind": "a light breeze"}
    model = Scripted(advice(weather="It is cold, wear gloves."))
    _, items, _ = compose(model, res)
    asked = model.seen[0]["contents"][-1].parts[-1].text
    assert '"weather": {"status": "ok", "facts": {"Temperature": "cold"' in asked and "6 °C" not in asked
    assert '"Sunset": "16:14"' in asked                                  # times stay numbers
    assert items[0]["facts"] == [["Temperature", "6 °C"], ["Wind", "18 km/h"]]   # the figures are still listed under it


def test_a_topic_given_in_words_may_not_quote_its_figures():
    res = results()
    res["weather"].words = {"Temperature": "cold", "Wind": "a light breeze"}
    res["weather"].said = "It will be cold, with a light breeze."
    model = Scripted(advice(), advice())                    # "It is 6 °C, wear gloves." twice
    summary, items, _ = compose(model, res)
    assert "rejected" in model.seen[1]["contents"][-1].parts[-1].text
    assert items[0]["text"] == "It will be cold, with a light breeze."               # falls back to the words
    assert items[1]["text"] == "Sunset is 16:14." and summary == "Yes."


def test_an_invented_number_is_sent_back_once():
    model = Scripted(advice(weather="It feels like -40 degrees."), advice())
    _, items, _ = compose(model, results())
    assert items[0]["text"] == "It is 6 °C, wear gloves." and "rejected" in model.seen[1]["contents"][-1].parts[-1].text


def test_numbers_that_stay_wrong_are_replaced_by_the_facts():
    bad = advice(sunset="Sunset is 4:14 pm.", summary="Go in 25 minutes.")
    summary, items, _ = compose(Scripted(bad, bad), results())
    assert summary == "Here is what I found for your ride." and items[1]["text"] == "Sunset: 16:14."
    assert items[0]["text"] == "It is 6 °C, wear gloves."               # the good ones stay


def test_an_unavailable_topic_has_no_numbers_or_facts():
    reply = advice(sunset="I could not check the sunset, it is probably 16:30.")
    _, items, _ = compose(Scripted(reply, reply), results(sunset=True))
    assert items[1]["status"] == "unavailable" and "facts" not in items[1] and not re.search(r"\d", items[1]["text"])


def test_unreadable_json_falls_back_to_the_facts():
    summary, items, _ = compose(Scripted(Reply(text="sorry"), Reply(text="sorry")), results())
    assert len(items) == 3 and items[2]["text"] == "Total climb: 38 m."


def test_street_numbers_are_allowed_in_the_summary_only():
    streets = [["One-way streets", "2193 m of the route goes against one-way streets"]]
    model = Scripted(advice(summary="Careful: 2193 m is against one-way streets.", weather="Walk 2193 m."), advice(weather="Walk 2193 m."))
    summary, recs, _ = briefing.compose(model, "s", [types.Content(role="user", parts=[types.Part(text="q")])], "q", results(), [], 5,
                                        streets)
    assert recs[0]["text"] == "Temperature: 6 °C. Wind: 18 km/h."        # a weather text may not quote it


def test_two_data_tools_bring_in_the_third_and_give_advice(monkeypatch):
    forecast(monkeypatch)
    heights(monkeypatch, boom=True)
    text = json.dumps({"summary": "Fine.", "weather": "Mild.", "sunset": "Light enough.", "elevation": "Not checked."})
    model = Scripted(wants("get_weather", "get_sunset"), Reply(text=text))
    events = []
    answer = loop.run(ChatRequest(**body()), model, TOOLS, events.append)
    assert [r["status"] for r in answer["recommendations"]] == ["ok", "ok", "unavailable"]
    assert answer["text"] == "Fine." and model.seen[-1]["tools"] == []
    assert {"weather", "sunset", "elevation", "advice"} <= {e["key"] for e in events}
    assert [s["chunk_id"] for s in answer["sources"]] == ["open-meteo"]


def test_one_data_tool_gives_a_plain_answer(monkeypatch):
    forecast(monkeypatch)
    from tests.test_advisor import says
    answer = loop.run(ChatRequest(**body()), Scripted(wants("get_weather"), says("Mild.")), TOOLS, lambda e: None)
    assert answer["text"] == "Mild." and "recommendations" not in answer


def test_the_offline_model_still_works(monkeypatch):
    heights(monkeypatch)
    answer = loop.run(ChatRequest(**body()), MockModel(), [elevation.tool], lambda e: None)
    assert answer["text"].startswith("This is the offline test model")
