import os
from pathlib import Path

# Regions come from tests/data/regions (Boston's region.json, graph, scores and cells) instead of the bucket, and the network
# that serves Boston from tests/data/networks/boston (its graph cut into resolution-7 tiles); set before api is imported
os.environ.setdefault("REGIONS_ROOT", str(Path(__file__).parent / "data" / "regions"))
os.environ.setdefault("NETWORKS_ROOT", str(Path(__file__).parent / "data" / "networks"))
# The model's yardstick: 1,000 cells drawn from the current model's validation predictions (predictions.parquet)
os.environ.setdefault("YARDSTICK_FILE", str(Path(__file__).parent / "data" / "yardstick.parquet"))

import pytest  # noqa: E402

from api import regions, routing, score_cache  # noqa: E402
from test_rides import database  # noqa: E402, F401  (the Firestore fake, for every test file that saves rides or memories)

# The test regions and networks hold the scores of the model they were made with; data/baselines/manifest.json names the
# model the app serves, which changes with every new model
regions.MODEL_RUN_ID = "dinov2_s-linear-seed42-ebcc811f"


@pytest.fixture(autouse=True)
def empty_score_cache():
    """Scores cached by one test must not stand in for the model in the next."""
    score_cache.clear()
    yield
    score_cache.clear()


@pytest.fixture(autouse=True)
def fresh_prepare():
    """A graph one test prepared must not stand in for the (often monkeypatched) graph of the next."""
    routing.clear_prepared()
    yield
    routing.clear_prepared()


@pytest.fixture(autouse=True)
def authenticated_route_tests(request):
    """Existing route tests exercise routing; auth tests use the real dependency."""
    if request.node.path.name == "test_auth.py":
        yield
        return
    from api.auth import require_user
    from api.service import app

    app.dependency_overrides[require_user] = lambda: {"uid": "route-test-user"}
    yield
    app.dependency_overrides.pop(require_user, None)
