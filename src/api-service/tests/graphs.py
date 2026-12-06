"""Road graphs for tests that do not go through a state network's tiles: the Boston test region's whole graph (what its
network, tests/data/networks/boston, must give back) and a network made of one toy graph."""
from functools import lru_cache
from pathlib import Path

import pyarrow.parquet as pq

from api import road_graph

BOSTON_GRAPH = Path(__file__).parent / "data" / "regions" / "city_ma_boston_big" / "graph"


@lru_cache(maxsize=1)
def whole_boston() -> road_graph.Graph:
    """The Boston test region's whole graph, from its graph/ folder (region-builder's prepare writes one per box)."""
    read = lambda name: pq.read_table(BOSTON_GRAPH / f"{name}.parquet")
    return road_graph.from_tables(read("nodes"), read("edges"), read("restrictions"))


class ToyNetwork:
    """Stands in for network.Network with one small graph for every ride: every cell has an aerial tile, and no cell a
    score computed in advance unless `scores` gives some (TileScore rows)."""

    def __init__(self, graph, scores=()):
        self.graph, self.scores = graph, list(scores)

    def area(self, start, end, max_detour=None, max_extra_m=None):
        return self.graph

    def imagery(self, cells) -> set:
        return set(cells)

    def precomputed(self, model_run_id, cells) -> list:
        wanted = set(cells)
        return [s for s in self.scores if s.h3_index in wanted]
