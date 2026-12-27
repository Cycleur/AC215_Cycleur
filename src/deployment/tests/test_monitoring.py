"""The files under monitoring/ fit together. Nothing here talks to Google Cloud."""
import json
import re
from pathlib import Path

MONITORING = Path(__file__).parents[1] / "monitoring"
METRICS = {p.stem: json.loads(p.read_text("utf-8")) for p in (MONITORING / "metrics").glob("*.json")}
TEXT = (MONITORING / "dashboard.json").read_text("utf-8")
TILES = json.loads(TEXT)["mosaicLayout"]["tiles"]


def test_every_metric_is_named_after_its_file_and_well_formed():
    for name, metric in METRICS.items():
        assert metric["name"] == name
        descriptor = metric["metricDescriptor"]
        assert {label["key"] for label in descriptor.get("labels", [])} == set(metric.get("labelExtractors", {}))
        # a metric collects a number exactly when it is a distribution; the others count lines
        assert (descriptor["valueType"] == "DISTRIBUTION") == ("valueExtractor" in metric) == ("bucketOptions" in metric)


def test_the_dashboard_draws_every_metric_and_no_other():
    # in PromQL the name is logging_googleapis_com:user_<name>_sum or _bucket
    drawn = set(re.findall(r"googleapis\.com/user/(\w+)", TEXT)) | set(re.findall(r"googleapis_com:user_(\w+)_(?:sum|bucket)", TEXT))
    assert drawn == set(METRICS)


def test_tiles_stay_on_the_grid_and_do_not_overlap():
    taken = set()
    for tile in TILES:
        x, y = tile.get("xPos", 0), tile.get("yPos", 0)
        cells = {(i, j) for i in range(x, x + tile["width"]) for j in range(y, y + tile["height"])}
        assert x + tile["width"] <= 48 and not cells & taken, tile["widget"]["title"]
        taken |= cells


def test_no_metric_or_chart_uses_an_identity():
    assert not re.search(r"\buid\b|email|analytics_id|user_id", TEXT + json.dumps(METRICS))
