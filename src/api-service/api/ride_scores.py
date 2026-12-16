"""Live scores of recent rides, so a follow-up message (POST /route/refine) can re-route without scoring the cells again.
Kept in memory per ride and never in score_cache; losing them on a restart only means planning the ride again.
"""
import threading
import time
from collections import OrderedDict

import numpy as np

KEEP_S = 30 * 60            # after the ride's last plan or refine
MAX_RIDES = 8               # a ride of 60,000 cells takes about 4 MB

_kept: OrderedDict = OrderedDict()      # key -> (when, {h3 cell: row}, float32 matrix)
_lock = threading.Lock()


def keep(key: tuple, scores: dict) -> None:
    """Keep a ride's scores, given as {h3 cell: 15 raw scores, NaN where missing}."""
    ids = list(scores)
    matrix = np.array([scores[c] for c in ids], dtype=np.float32).reshape(len(ids), -1)
    with _lock:
        _kept[key] = (time.monotonic(), {c: i for i, c in enumerate(ids)}, matrix)
        _kept.move_to_end(key)
        while len(_kept) > MAX_RIDES:
            _kept.popitem(last=False)


def get(key: tuple, cell_ids: list[str]) -> np.ndarray | None:
    """Kept scores for these cells, with NaN rows for cells not kept, or None if the ride has none or they expired.
    Reading resets the KEEP_S timer."""
    with _lock:
        kept = _kept.get(key)
        if kept is None or time.monotonic() - kept[0] > KEEP_S:
            _kept.pop(key, None)
            return None
        _kept[key] = (time.monotonic(), *kept[1:])
        _kept.move_to_end(key)
    _, index, matrix = kept
    out = np.full((len(cell_ids), matrix.shape[1]), np.nan)
    rows = [(j, index[c]) for j, c in enumerate(cell_ids) if c in index]
    if rows:
        at, src = zip(*rows)
        out[list(at)] = matrix[list(src)]
    return out


def clear() -> None:
    with _lock:
        _kept.clear()
