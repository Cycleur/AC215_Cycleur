import os
import threading

import pandas as pd
import pytest
import requests

os.environ.setdefault("GREENPATH_BUCKET", "test-bucket")
import cli  # noqa: E402

RUN = "test-run"


class Answer:
    """What requests.post returns: a status code and, when it is 200, the Model Service's JSON."""
    def __init__(self, status, ids=()):
        self.status_code, self.ids = status, list(ids)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"{self.status_code}")

    def json(self):
        return {"run_id": RUN, "results": [{"h3_index": h, "status": "ok", "scores": {"tree_canopy": 0.5, "grassland": 0.25}}
                                           for h in self.ids]}


@pytest.fixture
def calls(monkeypatch):
    """The waits slept and the /predict calls made, with no token and no real sleep."""
    made = {"sleeps": [], "posts": 0}
    monkeypatch.setattr(cli, "auth", lambda url: {})
    monkeypatch.setattr(cli.time, "sleep", lambda s: made["sleeps"].append(s))
    return made


def post_answering(calls, *answers):
    # each call gets the next answer: an exception to raise or a status code
    def post(url, json, headers, timeout):
        a = answers[min(calls["posts"], len(answers) - 1)]
        calls["posts"] += 1
        if isinstance(a, Exception):
            raise a
        return Answer(a, json["h3_indices"])
    return post


def test_a_dropped_network_and_a_busy_service_are_tried_again(monkeypatch, calls):
    monkeypatch.setattr(cli.requests, "post", post_answering(calls, requests.exceptions.ConnectionError("reset"),
                                                             requests.exceptions.ReadTimeout("no answer"), 503, 200))
    assert cli.predict("http://model", ["a", "b"])["results"][1]["h3_index"] == "b"
    assert calls["posts"] == 4 and calls["sleeps"] == list(cli.RETRY_WAITS[:3])


def test_a_network_that_stays_down_is_raised_after_the_last_try(monkeypatch, calls):
    monkeypatch.setattr(cli.requests, "post", post_answering(calls, requests.exceptions.ConnectionError("down")))
    with pytest.raises(requests.exceptions.ConnectionError):
        cli.predict("http://model", ["a"])
    assert calls["posts"] == len(cli.RETRY_WAITS) + 1 and calls["sleeps"] == list(cli.RETRY_WAITS)


def test_a_refused_call_is_raised_at_once(monkeypatch, calls):
    monkeypatch.setattr(cli.requests, "post", post_answering(calls, 403))
    with pytest.raises(requests.exceptions.HTTPError):
        cli.predict("http://model", ["a"])
    assert calls["posts"] == 1 and calls["sleeps"] == []


def test_when_a_batch_fails_the_batches_not_started_are_cancelled(monkeypatch, calls):
    started = []

    def predict_batch(url, ids):
        started.append(ids[0])
        threading.Event().wait(0.01)       # a call takes a while (time.sleep is replaced by the fixture)
        if ids[0] == 3:
            raise requests.exceptions.ConnectionError("down")
        return RUN, cli.Counter(ok=len(ids)), pd.DataFrame({"h3_index": ids})

    monkeypatch.setattr(cli, "predict_batch", predict_batch)
    monkeypatch.setattr(cli, "SCORE_WORKERS", 2)
    with pytest.raises(requests.exceptions.ConnectionError):
        cli.run_batches("r", "http://model", [[i] for i in range(2000)])
    assert len(started) < 100          # not the 2,000 the old code ran before it raised


class Health:
    def __init__(self, run_id):
        self.run_id = run_id

    def raise_for_status(self):
        pass

    def json(self):
        return {"status": "ok", "run_id": self.run_id}


class Bucket:
    """c.fs: which scores files are already there."""
    def __init__(self, *files):
        self.files = set(files)

    def exists(self, path):
        return path in self.files


@pytest.fixture
def region(monkeypatch, calls, tmp_path):
    """A region of 450 cells (400 with a tile) in a bucket with no scores yet; a Model Service scoring with RUN.
    Returns what was sent to the bucket: {path: bytes}."""
    cells = pd.DataFrame({"h3_index": [f"8a{i:013x}" for i in range(450)], "tile_ok": [i % 9 != 0 for i in range(450)]})
    read = pd.read_parquet
    monkeypatch.setattr(cli.pd, "read_parquet", lambda path, **kw: cells if str(path).startswith("gs://") else read(path, **kw))
    monkeypatch.setattr(cli, "model_url", lambda: "http://model")
    monkeypatch.setattr(cli.requests, "get", lambda url, headers, timeout: Health(RUN))
    monkeypatch.setattr(cli.requests, "post", post_answering(calls, 200))
    monkeypatch.setattr(cli.c, "fs", Bucket())
    monkeypatch.setattr(cli, "SCORES_DIR", tmp_path)
    sent = {}
    monkeypatch.setattr(cli.tiles, "_write_bytes", lambda data, path: sent.update({path: data}))
    return {"cells": cells, "sent": sent, "local": tmp_path / "r" / f"{RUN}.parquet"}


TARGET = f"gs://{cli.BUCKET}/regions/r/scores/{RUN}.parquet"


def test_scores_are_kept_on_this_machine_and_sent_to_the_bucket(region, calls):
    cli.score("r", model=RUN)
    sent, cells = region["sent"], region["cells"]
    assert list(sent) == [TARGET] and sent[TARGET] == region["local"].read_bytes()
    scores = pd.read_parquet(region["local"])
    assert scores.h3_index.tolist() == cells.h3_index[cells.tile_ok].tolist() and calls["posts"] == 2   # 400 cells, 200 a call
    assert list(scores.columns) == ["h3_index", "tree_canopy", "grassland"] and (scores.tree_canopy == 0.5).all()


def test_a_scores_file_already_there_is_never_replaced_unless_asked(region, calls, monkeypatch):
    monkeypatch.setattr(cli.c, "fs", Bucket(TARGET))
    with pytest.raises(SystemExit, match="already there"):
        cli.score("r")
    assert calls["posts"] == 0 and region["sent"] == {} and not region["local"].exists()     # not a single cell scored
    cli.score("r", overwrite=True)                       # finish scores again on purpose: its cells were made again
    assert list(region["sent"]) == [TARGET]


def test_a_service_with_another_model_scores_nothing(region, calls, monkeypatch):
    # e.g. an empty MODEL_SERVICE_URL: the live service, with the old model, instead of the new one
    monkeypatch.setattr(cli.requests, "get", lambda url, headers, timeout: Health("old-run"))
    with pytest.raises(SystemExit, match="not test-run"):
        cli.score("r", model=RUN)
    assert calls["posts"] == 0 and region["sent"] == {}


def test_a_model_that_changes_during_the_run_writes_nothing(region, calls, monkeypatch):
    monkeypatch.setattr(cli.requests, "get", lambda url, headers, timeout: Health("old-run"))   # /predict answers RUN
    with pytest.raises(AssertionError, match="changed model"):
        cli.score("r")
    assert region["sent"] == {} and not region["local"].exists()
