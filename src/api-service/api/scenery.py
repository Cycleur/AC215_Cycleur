"""What the satellite scores say about the land along a route, for ride advisor questions like "will I pass any grass?".
Each dimension is measured on the model's yardstick (api/yardstick.py), the same 0..1 scale as the map colours.
The scores see land cover from above, so grass means lawns, parks and fields alike, with no names."""
import numpy as np

from api.road_graph import Graph
from api.route_search import STRETCH
from api.schemas import DIMENSION_NAMES

HIGH = 0.6                 # a road counts as high in a dimension from here, on the 0..1 yardstick
MIN_SCORED = 0.5           # share of the route that must be scored before anything is said
GAP_M = 100.0              # two high runs closer than this are one stretch
MIN_STRETCH_M = 200.0      # a shorter stretch is not worth naming
MAX_STRETCHES = 3          # keep the longest, listed in route order


def _edge_scores(graph: Graph, cells: np.ndarray, X: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Mean raw score of the scored cells under each edge, shape (edges, dims); NaN where none is scored."""
    full = np.full((len(graph.cell_list), X.shape[1]), np.nan)
    full[cells] = X
    counts = graph.ptr[edges + 1] - graph.ptr[edges]
    edge_of = np.repeat(np.arange(len(edges)), counts)
    first = np.repeat(graph.ptr[edges] - (np.cumsum(counts) - counts), counts)
    rows = full[graph.flat[first + np.arange(counts.sum())]]
    known = ~np.isnan(rows)
    total, n = np.zeros((len(edges), X.shape[1])), np.zeros((len(edges), X.shape[1]))
    np.add.at(total, edge_of, np.where(known, rows, 0.0))
    np.add.at(n, edge_of, known)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, total / n, np.nan)


def _stretches(high: np.ndarray, start: np.ndarray, end: np.ndarray) -> list[list[float]]:
    """The high runs of edges as [from, to] metres from the start, close ones joined, short ones dropped."""
    edge = np.flatnonzero(np.diff(np.concatenate([[0], high.astype(np.int8), [0]])))
    runs: list[list[float]] = []
    for a, b in zip(edge[::2], edge[1::2]):
        if runs and start[a] - runs[-1][1] < GAP_M:
            runs[-1][1] = float(end[b - 1])
        else:
            runs.append([float(start[a]), float(end[b - 1])])
    kept = sorted((r for r in runs if r[1] - r[0] >= MIN_STRETCH_M), key=lambda r: r[0] - r[1])[:MAX_STRETCHES]
    return [[round(a), round(b)] for a, b in sorted(kept)]


def along(graph: Graph, cells: np.ndarray, X: np.ndarray, edges, reference: np.ndarray) -> dict[str, dict]:
    """Summary per dimension for a route given as edges in route order, or {} when too little is scored.
    Each entry has the length-weighted mean `level`, the `high_share` of the route at or above HIGH,
    and the `stretches` where it is high, as [from, to] metres from the start."""
    edges = np.asarray(edges, dtype=np.int64)
    if not len(edges) or X is None or not len(X) or not len(reference):
        return {}
    scores = _edge_scores(graph, cells, X, edges)
    length = graph.length[edges]
    end = np.cumsum(length)
    start, total = end - length, float(end[-1])
    lo, hi = np.percentile(reference, STRETCH, axis=0)
    span = np.where(hi - lo > 1e-9, hi - lo, np.inf)               # a dimension with no spread on the yardstick scales to 0
    scaled = np.clip((scores - lo) / span, 0, 1)
    out = {}
    for d, name in enumerate(DIMENSION_NAMES):
        scored = ~np.isnan(scaled[:, d])
        if total <= 0 or length[scored].sum() < MIN_SCORED * total:
            continue
        high = scored & (np.nan_to_num(scaled[:, d]) >= HIGH)
        out[name] = {"level": round(float((length[scored] * scaled[scored, d]).sum() / length[scored].sum()), 3),
                     "high_share": round(float(length[high].sum() / total), 3),
                     "stretches": _stretches(high, start, end)}
    return out
