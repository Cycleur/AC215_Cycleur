"""A road graph read into arrays (road_graph.from_tables, which network.py uses for its tiles): the same streets as in the
Parquet files, without a Python object per edge."""
import random

import numpy as np
import pyarrow.parquet as pq

from api import road_graph
from api.road_graph import ATTRIBUTES, Ragged
from tests.graphs import BOSTON_GRAPH as GRAPH, whole_boston


def test_every_edge_keeps_its_cells_points_and_attributes():
    edges = pq.read_table(GRAPH / "edges.parquet").to_pydict()
    nodes = pq.read_table(GRAPH / "nodes.parquet").to_pydict()
    g = whole_boston()
    assert g.m == len(edges["u"]) and g.n == len(nodes["lon"])
    assert isinstance(g.cells, Ragged) and isinstance(g.coords, Ragged)
    assert all(isinstance(c, (np.ndarray, tuple)) for c in g.attributes.values())    # arrays, not lists of Python objects
    sample = random.Random(0).sample(range(g.m), 500)
    for k in sample:
        assert [g.cell_list[i] for i in g.cells[k]] == edges["cells"][k]
        assert g.coords[k].tolist() == edges["coords"][k]
    for name in ATTRIBUTES:
        assert road_graph._pick(g.attributes[name], sample) == [edges[name][k] for k in sample]
    assert g.signal.tolist() == nodes["signal"] and g.cell_list == sorted(g.cell_list)
