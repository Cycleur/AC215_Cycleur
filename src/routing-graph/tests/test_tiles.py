import json

import h3
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from tiles import road_cells, split, sync, write_baselines, write_cells, write_graph, write_scores

# Four nodes in a row, about 1.6 km apart: at resolution 7 (about 1.2 km tiles) they fall in three tiles
LON = [-71.10, -71.08, -71.06, -71.04]
LAT = [42.35] * 4


def graph():
    nodes = pd.DataFrame({"node": range(4), "lon": LON, "lat": LAT, "signal": [False, True, False, False]})
    edges = pd.DataFrame({"u": [0, 1, 2, 3], "v": [1, 2, 3, 0], "length_m": [1640.0, 1640.0, 1640.0, 4920.0],
                          "highway": ["residential"] * 4, "cells": [["a"], ["b"], ["c"], ["d"]],
                          "coords": [[LON[u], 42.35, LON[v], 42.35] for u, v in [(0, 1), (1, 2), (2, 3), (3, 0)]],
                          "surface": [None, None, None, "asphalt"]})       # all unknown in most tiles
    return nodes, edges


def test_every_edge_is_in_the_tile_of_its_first_node_and_tiles_join_back_into_the_graph():
    nodes, edges = graph()
    parts = split(nodes, edges, res=7)
    assert set(parts) == {h3.latlng_to_cell(y, x, 7) for x, y in zip(LON, LAT)} and len(parts) == 3
    seen = []
    for tile, (n, e) in parts.items():
        ids = set(n["node"].to_pylist())
        assert all(h3.latlng_to_cell(LAT[u], LON[u], 7) == tile for u in e["u"].to_pylist())
        assert set(e["v"].to_pylist()) <= ids and set(e["u"].to_pylist()) <= ids     # the far ends come along
        assert n.schema == parts[next(iter(parts))][0].schema and e.schema == parts[next(iter(parts))][1].schema
        seen += e["edge"].to_pylist()
    assert sorted(seen) == [0, 1, 2, 3]                                                 # each edge exactly once


def test_a_network_folder_holds_tiles_cells_scores_and_its_description(tmp_path):
    nodes, edges = graph()
    rules = pd.DataFrame({"from_way": [1], "via": [1], "to_way": [2], "kind": ["no"]})
    info = write_graph(tmp_path, "tiny", nodes, edges, rules, regions=["r"], res=7)
    assert json.loads((tmp_path / "network.json").read_text()) == info
    assert info["tile_res"] == 7 and info["regions"] == ["r"] and info["ref_lat"] == 42.35
    assert sum(t["edges"] for t in info["tiles"].values()) == 4 and info["graph"]["nodes"] == 4
    tile = next(iter(info["tiles"]))
    assert pq.read_table(tmp_path / "graph" / tile / "edges.parquet").column_names[:3] == ["edge", "u", "v"]
    assert pq.read_table(tmp_path / "restrictions.parquet").num_rows == 1

    cells = [h3.latlng_to_cell(42.35, x, 10) for x in LON]
    by_tile = write_cells(tmp_path, pd.DataFrame({"h3_index": cells, "tile_ok": [True, True, False, True]}), res=7)
    assert sum(by_tile.values()) == 3 and sorted(by_tile) == sorted(f.stem for f in (tmp_path / "cells").glob("*.parquet"))
    written = sorted(h for f in (tmp_path / "cells").glob("*.parquet") for h in pq.read_table(f)["h3_index"].to_pylist())
    assert written == sorted(cells[:2] + cells[3:])
    scores = pd.DataFrame({"h3_index": cells, "tree_canopy": [0.1, 0.2, 0.3, 0.4]})
    assert sum(write_scores(tmp_path, "run1", scores, res=7).values()) == 4
    for f in (tmp_path / "scores" / "run1").glob("*.parquet"):
        rows = pq.read_table(f).to_pandas()
        assert {h3.cell_to_parent(h, 7) for h in rows.h3_index} == {f.stem}
        assert np.allclose(rows.tree_canopy, scores.set_index("h3_index").loc[rows.h3_index, "tree_canopy"])


def _region(root, name, lons, runs):
    """A region folder as region-builder writes it: region.json, cells.parquet, scores/<run>.parquet."""
    folder = root / name
    (folder / "scores").mkdir(parents=True)
    (folder / "region.json").write_text(json.dumps({"region": name}))
    cells = [h3.latlng_to_cell(42.35, x, 10) for x in lons]
    pd.DataFrame({"h3_index": cells, "tile_ok": True}).to_parquet(folder / "cells.parquet")
    for run in runs:
        pd.DataFrame({"h3_index": cells, "tree_canopy": 0.5}).to_parquet(folder / "scores" / f"{run}.parquet")
    return folder, cells


def test_the_road_cells_are_the_cells_of_every_edge_in_every_tile_once_each(tmp_path):
    nodes, edges = graph()
    edges["cells"] = [["a", "b"], ["b"], ["c", "a"], ["d"]]           # an edge's cells can be in another tile than its own
    write_graph(tmp_path, "tiny", nodes, edges, pd.DataFrame(columns=["from_way", "via", "to_way", "kind"]), res=7)
    assert road_cells(tmp_path) == ["a", "b", "c", "d"]


def test_sync_writes_the_cells_and_scores_of_every_region_and_replaces_an_earlier_sync(tmp_path):
    nodes, edges = graph()
    write_graph(tmp_path / "net", "tiny", nodes, edges, pd.DataFrame(columns=["from_way", "via", "to_way", "kind"]), res=7)
    east, east_cells = _region(tmp_path, "east", LON[2:], ["run1", "run2"])
    west, west_cells = _region(tmp_path, "west", LON[:3], ["run1"])          # shares a cell with east
    read = lambda folder: sorted(h for f in folder.glob("*.parquet") for h in pq.read_table(f)["h3_index"].to_pylist())

    info = sync(tmp_path / "net", [east, west])
    assert info["regions"] == ["east", "west"] and info["cells"] == 4 and info["scores"] == {"run1": 4, "run2": 2}
    assert info["baselines"] == {"run1": 4}                                    # run2 did not score west's cells
    tile = lambda lons: sorted({h3.cell_to_parent(h3.latlng_to_cell(42.35, x, 10), 7) for x in lons})
    assert info["cell_tiles"] == tile(LON[:4]) and info["score_tiles"] == {"run1": tile(LON[:4]), "run2": tile(LON[2:])}
    assert json.loads((tmp_path / "net" / "network.json").read_text())["regions"] == ["east", "west"]
    assert read(tmp_path / "net" / "cells") == sorted(set(east_cells + west_cells))

    info = sync(tmp_path / "net", [west])                                      # east no longer served: its files go
    assert info["regions"] == ["west"] and info["scores"] == {"run1": 3} and info["score_tiles"] == {"run1": tile(LON[:3])}
    assert read(tmp_path / "net" / "cells") == sorted(west_cells)
    assert read(tmp_path / "net" / "scores" / "run1") == sorted(west_cells)
    assert not (tmp_path / "net" / "scores" / "run2").exists()

    far, _ = _region(tmp_path, "far", [-72.5], ["run1"])                      # no road of the network there
    with pytest.raises(AssertionError, match="far is not on this network"):
        sync(tmp_path / "net", [west, far])
    assert json.loads((tmp_path / "net" / "network.json").read_text())["regions"] == ["west"]   # nothing changed


def test_a_new_graph_removes_the_tiles_of_the_old_one(tmp_path):
    nodes, edges = graph()
    rules = pd.DataFrame(columns=["from_way", "via", "to_way", "kind"])
    write_graph(tmp_path, "tiny", nodes, edges, rules, res=7)
    write_graph(tmp_path, "tiny", nodes.iloc[:2], edges.iloc[:1], rules, res=7)    # only the two western nodes
    assert sorted(p.name for p in (tmp_path / "graph").iterdir()) == sorted({h3.latlng_to_cell(42.35, x, 7) for x in LON[:2]})


def test_the_baseline_sample_is_drawn_once_and_every_model_that_scored_it_gets_its_scores(tmp_path):
    cells = [h3.latlng_to_cell(42.35, -71.10 + i * 0.003, 10) for i in range(50)]       # about 250 m apart: 50 cells
    old = pd.DataFrame({"h3_index": cells, "tree_canopy": np.linspace(0, 1, 50)})
    assert write_baselines(tmp_path, {"old": old}, n=20) == {"old": 20}
    sample = pq.read_table(tmp_path / "baselines" / "sample.parquet")["h3_index"].to_pylist()
    assert len(set(sample)) == 20 and set(sample) <= set(cells) and sample == sorted(sample)
    rows = pq.read_table(tmp_path / "baselines" / "old.parquet").to_pandas()
    assert rows.h3_index.tolist() == sample and np.allclose(rows.tree_canopy, old.set_index("h3_index").loc[sample, "tree_canopy"])

    new = old.iloc[::2]                                                 # a model that scored only half the cells
    more = pd.DataFrame({"h3_index": cells + ["8a2a1072b59ffff"], "tree_canopy": 0.5})
    assert write_baselines(tmp_path, {"new": new, "more": more}, n=20) == {"more": 20}     # new misses some sample cells
    assert pq.read_table(tmp_path / "baselines" / "sample.parquet")["h3_index"].to_pylist() == sample   # kept, not redrawn
    assert not (tmp_path / "baselines" / "new.parquet").exists()
    write_baselines(tmp_path, {"more": more}, n=20, resample=True, seed=1)
    assert pq.read_table(tmp_path / "baselines" / "sample.parquet")["h3_index"].to_pylist() != sample


def test_a_file_that_fails_to_write_is_written_again_and_the_error_comes_after_the_last_try(monkeypatch):
    # memory:// stands for gs://: a request that hung past the timeout (the network dropped) fails like this. fsspec keeps
    # a filesystem per thread, and the writers are threads: patch the class
    from fsspec.implementations.memory import MemoryFileSystem
    import tiles
    cells = pd.DataFrame({"h3_index": [h3.latlng_to_cell(42.35, -71.10, 10)], "tile_ok": [True]})
    tile = h3.latlng_to_cell(42.35, -71.10, 6)
    calls, write = [], MemoryFileSystem.pipe_file

    def flaky(self, path, data, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise TimeoutError("the network dropped")
        return write(self, path, data, **kwargs)

    def down(self, path, data, **kwargs):
        calls.append(path)
        raise TimeoutError("the network is down")

    monkeypatch.setattr(tiles.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(MemoryFileSystem, "pipe_file", flaky)
    fs = MemoryFileSystem()
    try:
        assert write_cells("memory://flaky", cells) == {tile: 1}
        assert len(calls) == 2 and fs.exists(f"memory://flaky/cells/{tile}.parquet")
        calls.clear()
        monkeypatch.setattr(MemoryFileSystem, "pipe_file", down)
        with pytest.raises(TimeoutError):
            write_cells("memory://down", cells)
        assert len(calls) == tiles.TRIES
    finally:
        for folder in ("/flaky", "/down"):
            if fs.exists(folder):
                fs.rm(folder, recursive=True)
