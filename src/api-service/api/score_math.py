"""Standardize scenery scores against an area (route_search.cell_mismatch uses it)."""
import numpy as np

# Until per-dimension model RMSE is available, use 0.05 as the standard-deviation floor.
PLACEHOLDER_RMSE = 0.05
Z_CLIP = 3.0
MUST_HAVE_MIN = 0.1


def standardize(X: np.ndarray, rmse: np.ndarray):
    # The floor avoids amplifying tiny differences; clipping limits outliers.
    mu = X.mean(axis=0)
    sigma = np.maximum(X.std(axis=0), rmse)
    return np.clip((X - mu) / sigma, -Z_CLIP, Z_CLIP), mu, sigma

