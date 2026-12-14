"""POST /route: preference parsing and model prediction are replaced by fakes; the road graph is a toy or the real Boston
one (on its test network)."""
import asyncio
import base64
import json
import random
import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import attractors, model_client, network, preference_parser, route_search, routing, score_cache, yardstick
from api.schemas import DIMENSION_NAMES, AgentResult, DimensionWeight, Preference, TileScore
from api.service import app
from tests.graphs import ToyNetwork
from tests.test_route_search import FAN_CELLS, FAN_D, FAN_S, fan_canopy, fan_graph

client = TestClient(app)
REGION = "city_ma_boston_big"           # the Boston of tests/data (the toy network replaces its network)
BODY = {"origin": {"lon": FAN_S[0], "lat": FAN_S[1]}, "destination": {"lon": FAN_D[0], "lat": FAN_D[1]}, "text": "shady ride",
        "region_id": REGION}
KINDS = ["shortest", "efficient", "balanced", "preferred"]
# The toy yardstick: tree canopy from 0 to 1, every other score 0.5 (the model's yardstick in the app, api/yardstick.py)
REFERENCE = np.full((20, len(DIMENSION_NAMES)), 0.5)
REFERENCE[:, DIMENSION_NAMES.index("tree_canopy")] = np.linspace(0.0, 1.0, 20)


def preference(weight=1.0, must_have=()):
    return AgentResult(preference=Preference(weights=[DimensionWeight(dimension="tree_canopy", reason="shade", weight=weight)],
                                             must_have=list(must_have)), attempts=[], used_fallback=False)


@pytest.fixture
def toy(monkeypatch):
    """A fan of five routes (8, 10, 12, 14 and 16 long) whose tree canopy grows with the length. Records what was sent to the model."""
    sent = []

    def predict(tiles, on_batch=None):
        sent.append([t.h3_index for t in tiles])
        rows = [TileScore(h3_index=t.h3_index, scores={**dict.fromkeys(DIMENSION_NAMES, 0.5), "tree_canopy": fan_canopy(t.h3_index)})
                for t in tiles]
        for i in range(0, len(rows), 2):                      # report two cells per batch, like the real client reports batches
            if on_batch:
                on_batch(rows[i:i + 2])
        return rows

    toy_network = ToyNetwork(fan_graph())        # every cell has an aerial tile, none a score computed in advance
    monkeypatch.setattr(network, "of_region", lambda region_id: toy_network)
    monkeypatch.setattr(yardstick, "current", lambda: REFERENCE)
    monkeypatch.setattr(preference_parser, "get_preference", lambda text: preference())
    monkeypatch.setattr(model_client, "predict", predict)
    return sent


def allow(monkeypatch, detour):
    """The toy graph's routes are 8 to 16 long: raise the limit so that more of them fit."""
    monkeypatch.setattr(route_search, "MAX_DETOUR", detour)


def stream_events(body):
    with client.stream("POST", "/route/stream", json=body) as response:
        assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson")
        return [json.loads(line) for line in response.iter_lines() if line]


def test_always_returns_the_shortest_route_and_three_different_options(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    response = client.post("/route", json=BODY)
    assert response.status_code == 200
    data = response.json()
    routes = {r["kind"]: r for r in data["routes"]}
    assert [r["kind"] for r in data["routes"]] == KINDS and data["recommended"] == "preferred"
    assert len({json.dumps(r["geometry"]) for r in routes.values()}) == 4                  # four different routes
    assert data["max_detour"] == 0.75 and data["improved"]
    assert [routes[k]["distance_m"] for k in KINDS] == [8.0, 10.0, 12.0, 14.0]
    assert routes["preferred"]["match"] == max(r["match"] for r in routes.values()) > routes["shortest"]["match"]
    assert all(r["detour"] <= data["max_detour"] + 1e-9 for r in routes.values())
    assert routes["preferred"]["profile"] == {"tree_canopy": 0.9} and routes["shortest"]["profile"] == {"tree_canopy": 0.0}
    # the land along each route, every dimension, for the advisor ("will I pass any grass?"): api/scenery.py
    assert all(set(r["scenery"]) == set(DIMENSION_NAMES) for r in routes.values())
    assert routes["preferred"]["scenery"]["tree_canopy"]["level"] > routes["shortest"]["scenery"]["tree_canopy"]["level"]
    assert data["geometry"] == routes["preferred"]["geometry"] and data["distance_m"] == 14.0   # single-route fields mirror the recommendation
    assert data["weights"][0]["dimension"] == "tree_canopy" and data["intensity"] == 1.0
    assert data["cells_scored"] == 8 and data["cells_without_score"] == 0 and not data["used_fallback"]
    assert set(data["timings_ms"]) == {"prepare", "parse_and_predict", "search", "response"}


def test_the_search_area_is_never_widened(toy):
    events = stream_events(BODY)                                                         # +50 % holds the 8, 10 and 12 long routes
    assert [e for e in events if e["type"] == "expand"] == [] and events[-1]["max_detour"] == 0.5
    assert events[0]["cells_total"] == 6 and [len(call) for call in toy] == [6]           # only those cells were predicted
    assert [r["kind"] for r in events[-1]["routes"]] == ["shortest", "efficient", "preferred"]


def test_three_options_even_when_no_route_fits_the_preference_better(toy, monkeypatch):
    allow(monkeypatch, 1.0)
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: [
        TileScore(h3_index=t.h3_index, scores=dict.fromkeys(DIMENSION_NAMES, 0.5)) for t in tiles])
    data = client.post("/route", json=BODY).json()
    assert [r["kind"] for r in data["routes"]] == KINDS and not data["improved"] and data["max_detour"] == 1.0
    assert len({json.dumps(r["geometry"]) for r in data["routes"]}) == 4
    assert data["recommended"] == "shortest"                 # other streets are offered, but no detour is worth riding


def test_only_the_cells_under_the_detour_ellipse_are_sent_to_the_model(toy):
    client.post("/route", json=BODY)
    assert len(toy) == 1 and sorted(toy[0]) == sorted(FAN_CELLS[:6])


def test_a_second_description_scores_nothing_new(toy):
    client.post("/route", json=BODY)
    client.post("/route", json={**BODY, "text": "along the water"})
    assert len(toy) == 1


def test_prescoring_reports_progress_and_planning_then_finds_the_cells_ready(toy):
    points = {k: BODY[k] for k in ("origin", "destination", "region_id")}
    with client.stream("POST", "/route/prescore", json=points) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]
    assert events[0] == {"type": "start", "cells_total": 6} and events[-1] == {"type": "done", "cells_total": 6}
    assert [e["done"] for e in events if e["type"] == "progress"] == [2, 4, 6]
    result = client.post("/route", json=BODY).json()
    assert len(toy) == 1 and result["cells_scored"] == 6 and result["cells_without_score"] == 0


def test_prescoring_reports_a_model_failure_and_planning_can_try_again(toy, monkeypatch):
    predict = model_client.predict
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: (_ for _ in ()).throw(model_client.ModelServiceError("down")))
    points = {k: BODY[k] for k in ("origin", "destination", "region_id")}
    with client.stream("POST", "/route/prescore", json=points) as response:
        assert json.loads(list(response.iter_lines())[-1]) == {"type": "error", "status": 502, "detail": "down"}
    monkeypatch.setattr(model_client, "predict", predict)
    assert client.post("/route", json=BODY).status_code == 200 and len(toy) == 1


def test_intensity_changes_the_recommendation_not_the_routes(toy, monkeypatch):
    strong = client.post("/route", json=BODY).json()
    monkeypatch.setattr(preference_parser, "get_preference", lambda text: preference(0.3))
    weak = client.post("/route", json=BODY).json()
    assert weak["intensity"] == 0.3 and [r["geometry"] for r in weak["routes"]] == [r["geometry"] for r in strong["routes"]]
    assert (weak["recommended"], strong["recommended"]) == ("efficient", "preferred")


def test_without_text_nothing_is_parsed_or_predicted(toy, monkeypatch):
    monkeypatch.setattr(preference_parser, "get_preference", lambda text: pytest.fail("Gemini must not be called"))
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: pytest.fail("the model must not be called"))
    data = client.post("/route", json={**BODY, "text": "  "}).json()
    assert [r["kind"] for r in data["routes"]] == ["shortest"] and data["recommended"] == "shortest" and data["weights"] == []
    assert data["routes"][0]["scenery"] == {}           # nothing scored: the advisor says the land was not estimated


# A photo of a place: a tiny JPEG is enough for the checks (preference_parser.read_image)
PHOTO = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + bytes(16)).decode()


def test_a_photo_alone_describes_the_ride(toy, monkeypatch):
    """A photo without words is a description too: it goes to the parser with the (empty) text, and the routes are planned."""
    seen = []
    monkeypatch.setattr(preference_parser, "get_preference", lambda text, image=None: seen.append((text, image)) or preference())
    data = client.post("/route", json={**BODY, "text": "", "image": PHOTO}).json()
    assert seen == [("", PHOTO)] and data["recommended"] == "preferred" and data["weights"][0]["dimension"] == "tree_canopy"
    client.post("/route", json={**BODY, "text": "not like this", "image": PHOTO})
    assert seen[-1] == ("not like this", PHOTO)


@pytest.mark.parametrize("image", ["data:image/gif;base64,R0lGODlh", "data:image/png;base64," + base64.b64encode(b"\xff\xd8\xff").decode(),
                                   "data:image/jpeg;base64,not base64!", "data:image/jpeg;base64," + "A" * preference_parser.IMAGE_MAX_CHARS])
def test_a_photo_that_is_not_a_jpeg_png_or_webp_is_refused(toy, monkeypatch, image):
    monkeypatch.setattr(preference_parser, "get_preference", lambda text, image=None: pytest.fail("Gemini must not be called"))
    assert client.post("/route", json={**BODY, "image": image}).status_code == 422
    with client.stream("POST", "/route/stream", json={**BODY, "image": image}) as response:
        assert response.status_code == 422


def test_a_place_without_scores_gets_the_shortest_route_only(toy, monkeypatch):
    """Cells without a score count as neutral, so with (almost) none scored the preference cannot tell routes apart."""
    allow(monkeypatch, 1.0)
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: [TileScore(h3_index=t.h3_index, status="no_naip_coverage", scores=None)
                                                                                for t in tiles])
    data = client.post("/route", json=BODY).json()
    assert data["cells_without_score"] == data["cells_scored"] == 10 and not data["improved"] and data["too_few_scores"]
    assert [r["kind"] for r in data["routes"]] == ["shortest"] and data["recommended"] == "shortest"
    assert data["intensity"] > 0 and data["routes"][0]["match"] < 1          # the wish is kept and the match is measured


def test_cells_without_a_prediction_are_counted_and_still_give_routes(toy, monkeypatch):
    allow(monkeypatch, 1.0)
    scored = set(FAN_CELLS[:4])                                                # 4 of 10: above MIN_SCORED_SHARE
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: [
        TileScore(h3_index=t.h3_index, scores={**dict.fromkeys(DIMENSION_NAMES, 0.5), "tree_canopy": fan_canopy(t.h3_index)})
        if t.h3_index in scored else TileScore(h3_index=t.h3_index, status="no_naip_coverage", scores=None) for t in tiles])
    data = client.post("/route", json=BODY).json()
    assert data["cells_without_score"] == 6 and data["cells_scored"] == 10 and not data["too_few_scores"]
    # Only the 10 long route has known canopy. The 12 and 14 long ones (no score: match 0.5) fit better than the shortest
    # route but worse than the 10 long one, so they are not offered: a longer option never fits worse than a shorter one.
    routes = {r["kind"]: r for r in data["routes"]}
    assert list(routes) == ["shortest", "balanced"] and routes["balanced"]["distance_m"] == 10.0
    assert data["recommended"] == "balanced" and data["improved"]


def test_errors_map_to_http_statuses(toy, monkeypatch):
    far = {**BODY, "origin": {"lon": -70.0, "lat": 42.35}}
    assert client.post("/route", json=far).status_code == 422
    assert client.post("/route", json={**BODY, "origin": {"lon": 0, "lat": 91}}).status_code == 422
    for error, status in [(model_client.ModelTimeoutError("slow"), 504), (model_client.ModelServiceError("down"), 502)]:
        monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None, error=error: (_ for _ in ()).throw(error))
        assert client.post("/route", json=BODY).status_code == status


def test_no_region_is_the_default():
    """Every place is treated the same: a request that does not say where it is gets 422, not Boston."""
    without = {k: v for k, v in BODY.items() if k != "region_id"}
    for path in ("/route", "/route/plan", "/route/prescore", "/route/stream"):
        assert client.post(path, json=without).status_code == 422
    assert client.post("/geocode", json={"q": "common"}).status_code == 422


def test_unknown_region_is_404():
    assert client.post("/route", json={**BODY, "region_id": "atlantis"}).status_code == 404
    assert client.post("/route", json={**BODY, "region_id": "../etc"}).status_code == 404
    assert client.post("/route/stream", json={**BODY, "region_id": "atlantis"}).status_code == 404
    assert client.post("/route/plan", json={k: BODY[k] for k in ("origin", "destination", "region_id")} | {"region_id": "atlantis"}).status_code == 404


def test_a_ride_prepares_once_for_plan_and_stream(toy, monkeypatch):
    calls, real = [], route_search.prepare
    monkeypatch.setattr(route_search, "prepare", lambda *a, **k: calls.append(a[1:]) or real(*a, **k))
    plan_body = {k: BODY[k] for k in ("origin", "destination", "region_id")}
    planned = client.post("/route/plan", json=plan_body).json()
    events = stream_events(BODY)                               # the same points and limits: the plan's prepare is reused
    assert len(calls) == 1 and events[-1]["type"] == "result" and events[0]["cells_total"] == len(planned["cells"])
    assert client.post("/route/plan", json={**plan_body, "max_detour": 0.75}).status_code == 200    # other limits
    assert len(calls) == 2


def test_a_ride_without_a_route_says_why():
    """422 with a code the app can act on (Boston test graph): far from every road, with the distance, or outside the area."""
    plan = lambda origin: client.post("/route/plan", json={"origin": origin, "destination": {"lon": -71.0655, "lat": 42.3550},
                                                             "region_id": REGION})
    far = plan({"lon": -71.0465, "lat": 42.3861})            # Boston Harbor, inside the graph's box
    assert far.status_code == 422
    body = far.json()
    assert body["code"] == "too_far_from_road" and body["which"] == "start" and body["distance_m"] > 500
    assert len(body["nearest"]) == 2 and all(isinstance(x, float) for x in body["nearest"])        # the nearest road node, [lon, lat]
    assert body["detail"] == f"The start is {body['distance_m']:,} m from the nearest road we route on. Choose a spot closer to a road."
    outside = plan({"lon": -70.0, "lat": 42.35})
    assert outside.status_code == 422
    assert outside.json() == {"detail": "The start is outside the area we cover.", "code": "outside_coverage", "which": "start"}


def test_boston_graph_plans_a_real_route(monkeypatch):
    """Smoke test with the real Boston graph (tests/data/regions): Cambridge Common to Boston Common with synthetic scores."""
    def predict(tiles, on_batch=None):
        rng = random.Random(0)
        return [TileScore(h3_index=t.h3_index, scores={name: rng.random() for name in DIMENSION_NAMES}) for t in tiles]

    monkeypatch.setattr(preference_parser, "get_preference", lambda text: preference())
    monkeypatch.setattr(model_client, "predict", predict)
    body = {"origin": {"lon": -71.1190, "lat": 42.3736}, "destination": {"lon": -71.0655, "lat": 42.3550}, "text": "shade",
            "score_source": "live", "region_id": REGION}                     # the synthetic scores, not Boston's precomputed ones
    response = client.post("/route", json=body)
    assert response.status_code == 200
    data = response.json()
    shortest = data["routes"][0]
    assert shortest["kind"] == "shortest" and 4000 < shortest["distance_m"] < 8000
    assert [r["kind"] for r in data["routes"]] == KINDS
    assert len({json.dumps(r["geometry"]) for r in data["routes"]}) == 4
    assert all(r["detour"] <= data["max_detour"] + 1e-6 for r in data["routes"]) and data["cells_scored"] > 50
    assert data["max_detour"] == pytest.approx(2000 / shortest["distance_m"], rel=1e-3)       # a long trip: capped in metres
    assert data["improved"] == any(r["match"] > shortest["match"] + route_search.MIN_GAIN for r in data["routes"][1:])
    assert shortest["geometry"]["coordinates"][0][0] == pytest.approx(-71.1190, abs=0.01)    # (lon, lat) order


def test_plan_returns_the_shortest_route_and_the_cells_to_predict(toy):
    data = client.post("/route/plan", json={k: BODY[k] for k in ("origin", "destination", "region_id")}).json()
    assert data["shortest"]["kind"] == "shortest" and data["shortest"]["distance_m"] == 8.0
    assert sorted(data["cells"]) == sorted(FAN_CELLS[:6]) and toy == []                  # nothing was predicted
    assert client.post("/route/plan", json={"origin": {"lon": 0, "lat": 0}, "destination": BODY["destination"], "region_id": REGION}).status_code == 422


def test_the_rider_can_allow_longer_routes(toy):
    points = {k: BODY[k] for k in ("origin", "destination", "region_id")}
    wide = client.post("/route/plan", json=points | {"max_detour": 1.0}).json()               # up to 16 long: every route of the fan
    assert sorted(wide["cells"]) == sorted(FAN_CELLS)
    capped = client.post("/route/plan", json=points | {"max_detour": 1.0, "max_extra_m": 4}).json()   # 4 m more at most: up to 12
    assert sorted(capped["cells"]) == sorted(FAN_CELLS[:6])
    assert client.post("/route/plan", json=points | {"max_detour": 2.0}).status_code == 422
    assert client.post("/route/plan", json=points | {"max_extra_m": 50000}).status_code == 422
    assert client.post("/route/plan", json=points | {"max_extra_m": 10000}).status_code == 200      # the app's +10 km


def test_stream_colours_cells_batch_by_batch_then_sends_the_result(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    events = stream_events(BODY)
    types = [e["type"] for e in events]
    assert types[0] == "start" and events[0]["cells_total"] == 8 and types[-1] == "result"
    assert types.index("preference") < types.index("cells")                      # colours need the preference first
    assert events[types.index("preference")]["intensity"] == 1.0
    batches = [e["values"] for e in events if e["type"] == "cells"]
    assert len(batches) == 4 and all(len(b) == 2 for b in batches)
    assert [e["done"] for e in events if e["type"] == "cells"] == [2, 4, 6, 8]
    match = {cell: value for batch in batches for cell, value in batch}
    assert len(match) == 8                                                       # every cell is coloured exactly once
    by_path = [match[FAN_CELLS[2 * k]] for k in range(4)]
    assert by_path == sorted(by_path) and by_path[0] == 0.0 and by_path[-1] > by_path[1]   # more canopy, better match
    assert events[-1]["area_mean"] == {"tree_canopy": 0.5}
    assert [r["kind"] for r in events[-1]["routes"]] == KINDS


def asgi_bodies(path, body, accept_encoding):
    """The response headers and the body of each message the app sends, straight from ASGI (TestClient joins them)."""
    messages = []

    async def run():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}
            await asyncio.Event().wait()                        # no disconnect while the answer streams

        async def send(message):
            messages.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
                 "headers": [(b"content-type", b"application/json"), (b"accept-encoding", accept_encoding.encode())],
                 "client": ("test", 1), "server": ("test", 80)}
        await app(scope, receive, send)

    asyncio.run(run())
    headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    return headers, [m["body"] for m in messages[1:] if m.get("body")]


def test_a_gzipped_stream_still_sends_each_event_as_it_comes(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    plain = stream_events(BODY)
    score_cache.clear()                                       # score the same ride again, batch by batch
    routing.clear_prepared()
    headers, bodies = asgi_bodies("/route/stream", BODY, "gzip")
    assert headers["content-encoding"] == "gzip"
    unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
    pieces = [unzip.decompress(b) for b in bodies]
    assert pieces[-1] == b"" and unzip.eof                    # the last message only closes the gzip stream
    pieces = pieces[:-1]
    assert all(piece.endswith(b"\n") for piece in pieces)    # each message ends on a whole event: flushed, not held back
    events = [json.loads(line) for line in b"".join(pieces).splitlines() if line]
    assert [e["type"] for e in events] == [e["type"] for e in plain] and len(pieces) == len(events)
    score_cache.clear()
    routing.clear_prepared()
    headers, _ = asgi_bodies("/route/stream", BODY, "identity")
    assert "content-encoding" not in headers


def test_live_scores_are_coloured_batch_by_batch_on_the_same_yardstick_as_precomputed_ones(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    cells = lambda events: [e["values"] for e in events if e["type"] == "cells"]
    live, precomputed = stream_events({**BODY, "score_source": "live"}), stream_events(BODY)
    assert cells(live) == cells(precomputed)                                   # one yardstick for both
    assert [len(b) for b in cells(live)] == [2, 2, 2, 2]                       # each batch coloured once, as it comes back
    values = {cell: value for batch in cells(live) for cell, value in batch}
    # canopy 0.6 on the yardstick's 2nd..98th percentile (0.02..0.98), not on the ride's own 0.1..0.9
    assert {values[c] for c in values if fan_canopy(c) == 0.6} == {0.604}
    assert live[-1]["area_mean"] == precomputed[-1]["area_mean"] == {"tree_canopy": 0.5}     # the yardstick's typical cell


def test_live_cells_without_a_score_are_sent_without_a_colour(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    real = model_client.predict

    def without_imagery_first(tiles, on_batch=None):      # the first two cells come back without a score
        def report(rows):
            on_batch([TileScore(h3_index=r.h3_index, scores=None, status="not_downloaded") if r.h3_index in first else r for r in rows])
        first = {t.h3_index for t in tiles[:2]}
        return real(tiles, report)

    monkeypatch.setattr(model_client, "predict", without_imagery_first)
    events = stream_events({**BODY, "score_source": "live"})
    batches = [e["values"] for e in events if e["type"] == "cells"]
    assert [len(b) for b in batches] == [2, 2, 2, 2]
    assert [v for _, v in batches[0]] == [None, None] and all(v is not None for b in batches[1:] for _, v in b)


def test_a_yardstick_that_cannot_be_read_is_reported_as_an_error(toy, monkeypatch):
    def unreadable():
        raise yardstick.YardstickError("Model m has no predictions.parquet")

    monkeypatch.setattr(yardstick, "current", unreadable)
    assert stream_events(BODY)[-1] == {"type": "error", "status": 500, "detail": "Model m has no predictions.parquet"}


def test_stream_reports_a_model_failure_as_an_event_and_input_errors_as_http_errors(toy, monkeypatch, capsys):
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: (_ for _ in ()).throw(model_client.ModelServiceError("down")))
    assert stream_events(BODY)[-1] == {"type": "error", "status": 502, "detail": "down"}
    log = json.loads(capsys.readouterr().out)
    assert log["event"] == "route_failed" and log["severity"] == "ERROR"
    assert log["stream_status_code"] == 502 and log["error_type"] == "ModelServiceError"
    assert client.post("/route/stream", json={**BODY, "origin": {"lon": -70.0, "lat": 42.35}}).status_code == 422


def test_stream_preserves_request_id_across_workers(toy, monkeypatch, capsys):
    from api.logging import downstream_headers
    predict, seen = model_client.predict, []

    def capture(tiles, on_batch=None):
        seen.append(downstream_headers())
        return predict(tiles, on_batch)

    monkeypatch.setattr(model_client, "predict", capture)
    response = client.post("/route/stream", json=BODY, headers={"X-Request-ID": "stream-request"})
    assert response.status_code == 200 and response.headers["X-Request-ID"] == "stream-request"
    assert seen and all(headers == {"X-Request-ID": "stream-request"} for headers in seen)
    output = capsys.readouterr().out
    log = json.loads(output)  # Exactly one summary, after the streamed result.
    assert log["event"] == "route_completed" and log["request_id"] == "stream-request"
    result = json.loads(response.text.splitlines()[-1])
    assert log["route_count"] == len(result["routes"]) and log["cell_count"] > 0
    # where the time went, so a slow request can be explained from the log alone
    assert log["timings_ms"] == result["timings_ms"]
    assert set(log["timings_ms"]) == {"prepare", "parse_and_predict", "search", "response"}
    assert log["score_source"] == "precomputed" and log["cells_precomputed"] == 0
    assert BODY["text"] not in output and "weights" not in output


def test_every_search_rides_through_the_stretches_that_fit_and_an_old_route_mode_is_ignored(toy, monkeypatch):
    """There is one way to search: attractors always (route_search.USE_ATTRACTORS). An app that still sends route_mode
    (standard or scenic, as before) gets the same search."""
    calls = []
    real = attractors.routes
    monkeypatch.setattr(attractors, "routes", lambda *a, **k: calls.append(1) or real(*a, **k))
    for extra in ({}, {"route_mode": "standard"}, {"route_mode": "scenic"}):
        assert client.post("/route/stream", json={**BODY, **extra}).status_code == 200
        assert calls.pop() == 1 and not calls


def test_live_scores_always_ask_the_model_and_never_use_the_cache(toy):
    points = {k: BODY[k] for k in ("origin", "destination", "region_id")}
    live = {"score_source": "live"}
    for _ in range(2):
        stream_events(BODY | live)
        with client.stream("POST", "/route/prescore", json=points | live) as response:
            list(response.iter_lines())
    assert len(toy) == 4 and all(sorted(cells) == sorted(toy[0]) for cells in toy)     # every request asked the model
    stream_events(BODY)                                       # not live: asks once, then the cache answers
    stream_events(BODY)
    assert len(toy) == 5


def test_candidates_show_the_length_match_tradeoff(toy, monkeypatch):
    allow(monkeypatch, 0.75)
    data = client.post("/route", json=BODY).json()
    candidates = data["candidates"]
    assert (candidates[0]["detour"], candidates[0]["kind"]) == (0.0, "shortest")
    assert {c["kind"] for c in candidates} >= set(KINDS)                                 # every offered route is listed
    best = next(c for c in candidates if c["kind"] == "preferred")
    assert best["match"] == next(r for r in data["routes"] if r["kind"] == "preferred")["match"]


def test_precomputed_scores_are_used_unless_live_is_asked(toy, monkeypatch):
    """Cells with a precomputed score are not sent to the Model Service; score_source=live sends them all."""
    known = set(FAN_CELLS[:3])
    network.of_region(REGION).scores = [
        TileScore(h3_index=c, scores={**dict.fromkeys(DIMENSION_NAMES, 0.5), "tree_canopy": fan_canopy(c)}) for c in known]
    assert client.post("/route", json=BODY).status_code == 200
    asked = {c for batch in toy for c in batch}
    assert asked and not asked & known
    toy.clear()
    assert client.post("/route", json={**BODY, "score_source": "live"}).status_code == 200
    assert known <= {c for batch in toy for c in batch}
