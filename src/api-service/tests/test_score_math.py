# Checks the standardization in score_math.py that route search uses to judge cells against their area: pure math, no
# Gemini calls, no cost. E.g. 4 cells with water scores 0, 0.2, 0.8, 0.4: the one with the most water is furthest above average.
import numpy as np
import pytest
from pydantic import ValidationError

from api import score_math
from api.schemas import DIMENSION_NAMES, TileScore

FLOOR = np.full(1, score_math.PLACEHOLDER_RMSE)


def z(values, rmse=FLOOR):
    return score_math.standardize(np.array(values, dtype=float).reshape(-1, 1), rmse)[0][:, 0]


# A higher score means further above the area's average, in the same order
def test_order_is_kept():
    row = z([0, 0.2, 0.8, 0.4])
    assert row[2] > row[3] > row[1] > row[0]


# Shifting every score by the same amount changes nothing: only "how far above average" counts
def test_mean_shift_does_not_change_result():
    assert z([0, 0.2, 0.8, 0.4]) == pytest.approx(z([0.1, 0.3, 0.9, 0.5]))


# Sigma floor: nearly equal scores (differences below the model's error) are not blown up into big differences
def test_sigma_floor_stops_noise_amplification():
    scores = [0.5, 0.505, 0.495, 0.5]
    assert max(abs(z(scores))) < 0.2
    assert max(abs(z(scores, rmse=np.zeros(1)))) > 1.0


# Clipping: one extreme cell is at most Z_CLIP standard deviations away
def test_z_is_clipped():
    assert max(z([0] * 99 + [1.0])) == pytest.approx(score_math.Z_CLIP)


# Every dimension is standardized on its own
def test_dimensions_are_independent():
    X = np.array([[0.0, 0.5], [1.0, 0.5]])
    Z, mu, sigma = score_math.standardize(X, np.full(2, score_math.PLACEHOLDER_RMSE))
    assert mu.tolist() == [0.5, 0.5] and Z[:, 1].tolist() == [0.0, 0.0] and Z[0, 0] < 0 < Z[1, 0]


# Range check: scores outside 0-1 from the model (e.g. 1.5, or 80 from a model still on a 0-100 scale) are rejected
@pytest.mark.parametrize("bad", [1.5, 80.0, -0.1])
def test_scores_outside_range_rejected(bad):
    with pytest.raises(ValidationError):
        TileScore(h3_index="t", scores={name: bad if name == "water_access" else 0.5 for name in DIMENSION_NAMES})
