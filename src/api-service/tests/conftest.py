import pytest

from api import score_cache


@pytest.fixture(autouse=True)
def empty_score_cache():
    """Scores cached by one test must not stand in for the model in the next."""
    score_cache.clear()
    yield
    score_cache.clear()
