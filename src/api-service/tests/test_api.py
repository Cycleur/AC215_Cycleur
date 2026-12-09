import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import preference_parser
from api.schemas import DIMENSION_NAMES, Preference, TileScore
from api.service import app

# Independent copy of the handoff targets catches accidental schema changes.
TARGETS = "tree_canopy forest_environment grassland open_landscape road_width water_access urban_density street_enclosure farmland_pastoral industrial_area historic_character commercial_district scenic_appeal architectural_character visual_clutter".split()


def test_dimension_contract():
    assert DIMENSION_NAMES == TARGETS
    assert "hilly_terrain" not in preference_parser.SYSTEM_INSTRUCTION
    with pytest.raises(ValidationError):
        Preference(must_have=["hilly_terrain"])
    for scores in [dict.fromkeys(TARGETS[:-1], 0.5), dict.fromkeys(TARGETS + ["hilly_terrain"], 0.5),
                   dict.fromkeys(TARGETS, float("nan"))]:
        with pytest.raises(ValidationError):
            TileScore(h3_index="a", scores=scores)
    for status in ["not_downloaded", "no_naip_coverage", "mostly_black"]:
        assert TileScore(h3_index="a", status=status, scores=None).scores is None
        with pytest.raises(ValidationError):
            TileScore(h3_index="a", status=status, scores=dict.fromkeys(TARGETS, 0.5))
    with pytest.raises(ValidationError):
        TileScore(h3_index="a", scores=None)


def test_region_and_routing_contracts():
    client = TestClient(app)
    assert client.post("/score", json={"text": "ride"}).status_code == 404          # the heatmap endpoint is gone
    assert [r["region_id"] for r in client.get("/regions").json()["regions"]] == ["city_ma_boston_big"]
    assert client.post("/route", json={}).status_code == 422
    # Without text only the shortest route is computed, so no Gemini or Model Service call is made.
    response = client.post("/route", json={"origin": {"lat": 42.36, "lon": -71.06}, "destination": {"lat": 42.37, "lon": -71.07},
                                            "region_id": "city_ma_boston_big"})
    assert response.status_code == 200 and [r["kind"] for r in response.json()["routes"]] == ["shortest"]
