import os
from pathlib import Path

# Regions come from tests/data/regions (Boston's graph, scores and cells) instead of the bucket; set before api is imported
os.environ.setdefault("REGIONS_ROOT", str(Path(__file__).parent / "data" / "regions"))
os.environ.setdefault("DEFAULT_REGION", "city_ma_boston_big")      # the Boston in tests/data/regions

import pytest  # noqa: E402

from api import score_cache  # noqa: E402


@pytest.fixture(autouse=True)
def empty_score_cache():
    """Scores cached by one test must not stand in for the model in the next."""
    score_cache.clear()
    yield
    score_cache.clear()
