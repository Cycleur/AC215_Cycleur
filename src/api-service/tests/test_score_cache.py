"""The score cache with a fake Model Service."""
import threading

import pytest

from api import model_client, score_cache
from api.dimensions import DIMENSION_NAMES
from api.schemas import TileScore


def row(cell, value=0.5):
    return TileScore(h3_index=cell, scores=dict.fromkeys(DIMENSION_NAMES, value))


@pytest.fixture
def model(monkeypatch):
    sent = []

    def predict(tiles, on_batch=None):
        sent.append([t.h3_index for t in tiles])
        rows = [row(t.h3_index) for t in tiles]
        if on_batch:
            on_batch(rows)
        return rows

    monkeypatch.setattr(model_client, "predict", predict)
    monkeypatch.setattr(model_client, "last_run_id", "run-1")
    return sent


def test_only_new_cells_are_sent_and_the_order_is_kept(model):
    score_cache.predict(["a", "b"])
    seen = []
    rows = score_cache.predict(["c", "b", "a"], lambda batch: seen.append([r.h3_index for r in batch]))
    assert model == [["a", "b"], ["c"]] and [r.h3_index for r in rows] == ["c", "b", "a"]
    assert sorted(sum(seen, [])) == ["a", "b", "c"]                      # cached cells are reported too, once


def test_a_cell_being_predicted_is_waited_for_not_sent_again(monkeypatch):
    sent, release, started = [], threading.Event(), threading.Event()

    def slow(tiles, on_batch=None):
        sent.append([t.h3_index for t in tiles])
        if len(sent) == 1:
            started.set()
            assert release.wait(5)
        return [row(t.h3_index) for t in tiles]

    monkeypatch.setattr(model_client, "predict", slow)
    results = {}
    first = threading.Thread(target=lambda: results.update(first=score_cache.predict(["a", "b"])))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=lambda: results.update(second=score_cache.predict(["b", "c"])))
    second.start()
    second.join(0.3)
    assert second.is_alive()                       # it asked for "c" and now waits for "b"
    release.set()
    first.join(5), second.join(5)
    assert sent == [["a", "b"], ["c"]] and [r.h3_index for r in results["second"]] == ["b", "c"]


def test_a_failed_prediction_is_not_cached_and_releases_the_cells(model, monkeypatch):
    predict = model_client.predict
    monkeypatch.setattr(model_client, "predict", lambda tiles, on_batch=None: (_ for _ in ()).throw(model_client.ModelServiceError("down")))
    with pytest.raises(model_client.ModelServiceError):
        score_cache.predict(["a"])
    assert score_cache._pending == {}
    monkeypatch.setattr(model_client, "predict", predict)
    assert score_cache.predict(["a"])[0].h3_index == "a" and model == [["a"]]


def test_another_model_or_old_entries_are_scored_again(model, monkeypatch):
    score_cache.predict(["a"])
    monkeypatch.setattr(model_client, "last_run_id", "run-2")
    score_cache.predict(["b"])                      # the new model answers: what the old one said is dropped
    score_cache.predict(["a", "b"])
    assert model == [["a"], ["b"], ["a"]]
    monkeypatch.setattr(score_cache, "TTL_S", -1)
    score_cache.predict(["z"]), score_cache.predict(["z"])
    assert model[-2:] == [["z"], ["z"]]
