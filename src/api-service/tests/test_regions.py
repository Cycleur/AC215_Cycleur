from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Forbidden, NotFound

from api import regions, road_graph
from api.schemas import DIMENSION_NAMES


def test_regions_from_the_fixture_folder():
    assert regions.list_regions() == [{"region_id": "city_ma_boston_big", "name": "Boston, Massachusetts",
                                       "bbox": [-71.122398, 42.330881, -71.052189, 42.381498], "timezone": "America/New_York"}]
    cells = regions.cells("city_ma_boston_big")
    assert len(cells) == 2009 and len(set(cells)) == 2009
    assert road_graph.load("city_ma_boston_big").n > 1000
    assert regions.baseline("city_ma_boston_big").shape == (2009, len(DIMENSION_NAMES))


def test_precomputed_rows_only_for_known_cells():
    cell = regions.cells("city_ma_boston_big")[0]
    rows = regions.precomputed("city_ma_boston_big", [cell, "8a2a1072b59ffff"])
    assert [r.h3_index for r in rows] == [cell] and rows[0].status == "ok" and set(rows[0].scores) == set(DIMENSION_NAMES)


@pytest.mark.parametrize("region_id", ["../other", "Boston", "nowhere"])
def test_unknown_regions(region_id):
    with pytest.raises(regions.UnknownRegionError):
        regions.cells(region_id)
    with pytest.raises(road_graph.UnknownGraphError):
        road_graph.load(region_id)
    assert regions.baseline(region_id) is None


@pytest.mark.parametrize("error,expected", [(NotFound("missing"), regions.UnknownRegionError),
                                           (Forbidden("denied"), regions.RegionLoadError)])
def test_bucket_path_and_errors(monkeypatch, error, expected):
    client = Mock()
    monkeypatch.setattr(regions, "ROOT", None)
    monkeypatch.setattr(regions.storage, "Client", client)
    monkeypatch.setenv("GREENPATH_BUCKET", "bucket")
    blob = client.return_value.bucket.return_value.blob
    blob.return_value.download_as_bytes.return_value = b"{}"
    assert regions.read("city_x", "region.json") == b"{}"
    client.return_value.bucket.assert_called_with("bucket")
    blob.assert_called_with("regions/city_x/region.json")
    blob.return_value.download_as_bytes.side_effect = error
    with pytest.raises(expected):
        regions.read("city_x", "cells.parquet")
