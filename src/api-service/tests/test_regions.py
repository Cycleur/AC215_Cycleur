import json
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Forbidden, NotFound

from api import network, regions, road_graph
from api.schemas import DIMENSION_NAMES


def test_the_regions_served_are_the_ones_the_networks_list():
    assert network.served() == ["city_ma_boston_big"]                  # tests/data/networks/boston lists it
    assert regions.list_regions(network.served()) == [{"region_id": "city_ma_boston_big", "name": "Boston, Massachusetts",
                                                       "bbox": [-71.122398, 42.330881, -71.052189, 42.381498],
                                                       "timezone": "America/New_York", "outline": None}]
    assert regions.baseline("city_ma_boston_big").shape == (2009, len(DIMENSION_NAMES))


def test_a_whole_state_comes_with_its_outline(tmp_path, monkeypatch):
    shape = {"type": "MultiPolygon", "coordinates": [[[[-71.5, 42.0], [-71.0, 42.0], [-71.0, 42.5], [-71.5, 42.0]]]]}
    (tmp_path / "state_ma").mkdir()
    (tmp_path / "state_ma" / "region.json").write_text('{"name": "Massachusetts", "bbox": [-71.5, 42.0, -71.0, 42.5]}')
    (tmp_path / "state_ma" / "outline.json").write_text(json.dumps(shape))
    monkeypatch.setattr(regions, "ROOT", str(tmp_path))
    regions.info.cache_clear()
    regions.outline.cache_clear()
    try:
        assert regions.list_regions(["state_ma"]) == [{"region_id": "state_ma", "name": "Massachusetts", "bbox": [-71.5, 42.0, -71.0, 42.5],
                                                       "timezone": None, "outline": shape}]
    finally:
        regions.info.cache_clear()
        regions.outline.cache_clear()


@pytest.mark.parametrize("region_id", ["../other", "Boston", "nowhere"])
def test_unknown_regions(region_id):
    with pytest.raises(regions.UnknownRegionError):
        regions.info(region_id)
    with pytest.raises(road_graph.UnknownGraphError):
        network.serving(region_id)
    assert regions.baseline(region_id) is None


@pytest.mark.parametrize("error,expected", [(NotFound("missing"), regions.UnknownRegionError),
                                           (Forbidden("denied"), regions.RegionLoadError)])
def test_bucket_path_and_errors(monkeypatch, error, expected):
    monkeypatch.delenv("GREENPATH_STORAGE_CREDENTIALS", raising=False)
    client = Mock()
    monkeypatch.setattr(regions, "ROOT", None)
    monkeypatch.setattr(regions.storage, "Client", client)
    monkeypatch.setenv("GREENPATH_BUCKET", "bucket")
    blob = client.return_value.bucket.return_value.blob
    blob.return_value.download_as_bytes.return_value = b"{}"
    assert regions.read("city_x", "region.json") == b"{}"
    client.return_value.bucket.assert_called_with("bucket")
    regions.read("city_x", "region.json")
    client.assert_called_once()                        # one client for every file read
    blob.assert_called_with("regions/city_x/region.json")
    blob.return_value.download_as_bytes.side_effect = error
    with pytest.raises(expected):
        regions.read("city_x", "cells.parquet")


def test_storage_override_preserves_default_credentials(monkeypatch):
    client = Mock()
    monkeypatch.setattr(regions.storage, "Client", client)
    monkeypatch.setenv("GCP_PROJECT", "project")
    monkeypatch.setenv("GREENPATH_STORAGE_CREDENTIALS", "/secrets/data.json")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/llm.json")
    monkeypatch.setenv("GREENPATH_BUCKET", "bucket")
    regions._bucket()
    client.from_service_account_json.assert_called_once_with("/secrets/data.json", project="project")
    client.from_service_account_json.return_value.bucket.assert_called_once_with("bucket")
    client.assert_not_called()
    import os
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/secrets/llm.json"


def test_region_listing_storage_failure_is_json_503(monkeypatch):
    from fastapi.testclient import TestClient
    from api.service import app

    monkeypatch.setattr(regions, "ROOT", None)
    monkeypatch.setattr(network, "ROOT", None)                        # the networks are listed from the bucket
    network.clear()
    bucket = Mock()
    # GCS performs the request while iterating its lazy result.
    def denied(**kwargs):
        yield from ()
        raise Forbidden("private account details")
    bucket.list_blobs.side_effect = denied
    monkeypatch.setattr(regions, "_bucket", lambda: bucket)
    response = TestClient(app).get("/regions")
    network.clear()
    assert response.status_code == 503
    assert "storage credentials" in response.json()["detail"]
    assert "private account" not in response.text


def test_the_time_zone_of_a_ride_is_that_of_its_start_in_a_region_that_spans_several(tmp_path, monkeypatch):
    import h3
    monkeypatch.setattr(regions, "ROOT", str(tmp_path))
    boston, los_angeles = (-71.06, 42.36), (-118.24, 34.05)
    cell = lambda point: h3.latlng_to_cell(point[1], point[0], 4)
    for name, info in (("zones_us", {"timezones": {"America/New_York": [cell(boston)], "America/Los_Angeles": [cell(los_angeles)]}}),
                       ("zones_ma", {"timezone": "America/New_York"}), ("zones_none", {})):
        (tmp_path / name).mkdir()
        (tmp_path / name / "region.json").write_text(json.dumps(info))
    assert regions.time_zone("zones_us", *boston) == "America/New_York" and regions.time_zone("zones_us", *los_angeles) == "America/Los_Angeles"
    assert regions.time_zone("zones_us", 0.0, 51.5) is None                    # nowhere in the region: the rider's own clock is used
    assert regions.time_zone("zones_ma", *los_angeles) == "America/New_York" and regions.time_zone("zones_none", *boston) is None


def test_a_region_can_be_in_the_bucket_of_the_networks(monkeypatch):
    monkeypatch.setattr(regions, "ROOT", None)
    held = {(None, "regions/state_ma/region.json"): b"ma", ("country", "regions/us/region.json"): b"us"}

    def bucket(name=None):
        def download(path):
            if (name, path) not in held:
                raise NotFound(path)
            return held[name, path]
        return Mock(blob=lambda path: Mock(download_as_bytes=lambda timeout: download(path)))
    monkeypatch.setattr(regions, "_bucket", bucket)
    assert regions.read("state_ma", "region.json") == b"ma"
    with pytest.raises(regions.UnknownRegionError):
        regions.read("us", "region.json")
    monkeypatch.setenv("NETWORKS_BUCKET", "country")
    assert regions.read("us", "region.json") == b"us" and regions.read("state_ma", "region.json") == b"ma"
    with pytest.raises(regions.UnknownRegionError):
        regions.read("state_xx", "region.json")
