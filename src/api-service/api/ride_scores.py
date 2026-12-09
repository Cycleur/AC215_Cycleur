"""Live scores of a ride, kept a while after it was planned, so a follow-up message can change its chosen route
(POST /route/refine) without scoring the cells again.

Live scores are never kept in score_cache (each live request really asks the Model Service). These are kept per ride, keyed by
the ride's id in the app and its prepared area, and read only by that ride's own refine requests. In memory: the API runs as
one instance, and a restart or an idle instance only means the ride has to be planned again. Precomputed scores need none
of this: score_cache already has them.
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
    """scores: {h3 cell: 15 raw scores, NaN for none}."""
    ids = list(scores)
    matrix = np.array([scores[c] for c in ids], dtype=np.float32).reshape(len(ids), -1)
    with _lock:
        _kept[key] = (time.monotonic(), {c: i for i, c in enumerate(ids)}, matrix)
        _kept.move_to_end(key)
        while len(_kept) > MAX_RIDES:
            _kept.popitem(last=False)


def get(key: tuple, cell_ids: list[str]) -> np.ndarray | None:
    """The kept scores of these cells (NaN rows for cells not kept), or None when the ride has none (expired or never kept).
    Reading counts as a use: the scores are kept KEEP_S longer."""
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
