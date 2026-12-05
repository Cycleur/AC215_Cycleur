"""The regression runner (regression/run.py): its HTTP mode reads the app's real responses, and compare reports changes."""
import json

import pytest
from fastapi.testclient import TestClient

from api import model_client
from api.schemas import TileScore
from api.service import app
from regression import run
from regression.cases import load_cases


@pytest.fixture
def through_the_api(monkeypatch):
    """run_http's HTTP client talks to the API in this process; Gemini is the offline keyword substitute, and the few
    cells of the test region without a precomputed score stay unscored instead of going to the Model Service."""
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: [
        TileScore(h3_index=t.h3_index, status="not_downloaded", scores=None) for t in tiles])
    monkeypatch.setattr("httpx.Client", lambda **kwargs: TestClient(app, headers=kwargs.get("headers")))


def test_http_mode_records_routes_timings_and_expected_errors(through_the_api):
    cases = load_cases("city_ma_boston_big", ["back_bay_short", "outside_test_region"])
    rows = []
    run.run_http(cases, "http://testserver", "", "test-token", rows.append)
    ok, error = rows
    assert ok["status"] == "ok" and ok["routes"][0]["kind"] == "shortest" and ok["over_limit"] == []
    assert set(ok["timings_ms"]) == {"prepare", "parse_and_predict", "search", "response"}
    assert ok["max_detour"] == pytest.approx(cases[0].max_detour) and ok["total_ms"] >= ok["plan_ms"]
    assert error["status"] == "error" and error["error_status"] == 422


def test_compare_reports_changed_routes_and_options_over_the_limit():
    route = lambda kind, geometry, detour: {"kind": kind, "distance_m": 1000 * (1 + detour), "detour": detour, "match": 0.5,
                                            "geometry": geometry}
    row = lambda options, over: {"key": "r/a", "status": "ok", "max_detour": 0.5, "total_ms": 2000.0, "timings_ms": {"search": 1000.0},
                                 "routes": [route("shortest", "s", 0.0), *options], "over_limit": over}
    before = {"label": "before", "mode": "local", "results": [row([route("preferred", "p", 0.8)], ["preferred"])]}
    after = {"label": "after", "mode": "local", "results": [row([route("preferred", "q", 0.4)], [])]}
    report = run.compare(before, after)
    assert "**changed**" in report and "+80% → +40%" in report
    assert "Options over the detour limit in after: none" in report
    assert json.dumps(before)            # snapshots are plain JSON


def test_compare_measures_fit_at_equal_detour_with_one_yardstick():
    route = lambda kind, detour: {"kind": kind, "distance_m": 1000 * (1 + detour), "detour": detour, "match": 0.5,
                                  "geometry": kind + str(detour)}
    row = lambda *detours: {"key": "r/a", "status": "ok", "preference": "shade", "max_detour": 1.0, "total_ms": 1.0,
                            "timings_ms": {}, "over_limit": [], "routes": [route("shortest", 0.0)]
                            + [route(k, d) for k, d in zip(("efficient", "balanced", "preferred"), detours)]}
    before, after = row(0.1, 0.4, 0.9), row(0.1, 0.45, 0.9)
    yard = {0.4: 0.6, 0.45: 0.7}
    fixed = lambda r: [0.2] + [yard.get(o["detour"], 0.5) for o in r["routes"][1:]]
    report = run.compare({"mode": "local", "results": [before]}, {"mode": "local", "results": [after]}, fixed=fixed)
    assert "best ≤ +50%" in report and "0.600 → 0.700 (**+0.100**)" in report
    assert "Within +50%: mean Δ +0.100; better in 1, worse in 0" in report
    assert "Within +20%: mean Δ +0.000" in report


def test_the_yardstick_measures_a_real_route_between_0_and_1(through_the_api):
    from regression.yardstick import fixed_matches

    rows = []
    run.run_http(load_cases("city_ma_boston_big", ["kendall_common"]), "http://testserver", "", "t", rows.append)
    matches = fixed_matches(rows[0])
    assert len(matches) == len(rows[0]["routes"]) and all(0 <= m <= 1 for m in matches)
    assert fixed_matches({**rows[0], "routes": [{k: v for k, v in r.items() if k != "line"} for r in rows[0]["routes"]]}) is None
    old = {**rows[0], "routes": [{**{k: v for k, v in r.items() if k != "line"}, "coords": run.route_coords(r)} for r in rows[0]["routes"]]}
    assert fixed_matches(old) == matches                               # snapshots from before the encoded lines


def test_route_lines_are_stored_encoded_and_read_back_to_one_metre():
    coords = [(-71.0773, 42.3499), (-71.07731, 42.35012), (-70.99999, 42.40001), (-71.5, 42.18)]
    line = run.encode_line(coords)
    assert run.decode_line(line) == [[x, y] for x, y in coords] and len(line) < 40
    assert run.encode_line([]) == "" and run.decode_line("") == []
