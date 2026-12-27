import os
from pathlib import Path

# Read regions and networks from the Boston fixtures in tests/data instead of the bucket.
# These must be set before api is imported.
os.environ.setdefault("REGIONS_ROOT", str(Path(__file__).parent / "data" / "regions"))
os.environ.setdefault("NETWORKS_ROOT", str(Path(__file__).parent / "data" / "networks"))
# Yardstick: 1,000 cells sampled from the model's validation predictions
os.environ.setdefault("YARDSTICK_FILE", str(Path(__file__).parent / "data" / "yardstick.parquet"))

import pytest  # noqa: E402

from api import regions, routing, score_cache  # noqa: E402
from test_rides import database  # noqa: E402, F401  (the Firestore fake, for every test file that saves rides or memories)

# Pin the model the test data was scored with. The served model comes from data/baselines/manifest.json and changes
# with every release.
regions.MODEL_RUN_ID = "dinov2_s-linear-seed42-ebcc811f"


@pytest.fixture(autouse=True)
def empty_score_cache():
    """Scores cached by one test must not stand in for the model in the next."""
    score_cache.clear()
    yield
    score_cache.clear()


@pytest.fixture(autouse=True)
def fresh_prepare():
    """A graph prepared by one test must not leak into the next, which often monkeypatches its own."""
    routing.clear_prepared()
    yield
    routing.clear_prepared()


@pytest.fixture(autouse=True)
def no_real_logins(monkeypatch):
    """Deleting an account must never reach a real Firebase project, whatever credentials this computer has."""
    from api.routers import rides
    monkeypatch.setattr(rides, "delete_login", lambda uid: True)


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
