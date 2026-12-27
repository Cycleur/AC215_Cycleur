"""Tests for main.py's endpoints and their log lines, using the stand-ins in conftest.py."""
import json

import pytest
from fastapi.testclient import TestClient

import main
import scorer
from conftest import TARGETS, png

client = TestClient(main.app)


def logged(capsys, event):
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return [line for line in lines if line["event"] == event]


def test_health_names_the_model_and_how_many_cells_it_knows():
    assert client.get("/health").json() == {"status": "ok", "run_id": "test-run", "training_id": "test-training",
                                            "targets": TARGETS, "cells": 4, "image_format": "png", "device": "cpu"}


def test_predict_answers_every_cell_and_logs_one_line(capsys):
    response = client.post("/predict", json={"h3_indices": ["a", "c", "unknown"]}, headers={"x-request-id": "req-1"})
    assert response.status_code == 200
    assert response.json()["run_id"] == "test-run"
    assert [r["status"] for r in response.json()["results"]] == ["ok", "no_naip_coverage", "not_downloaded"]
    assert response.json()["usage"]["device"] == scorer.DEVICE and response.json()["usage"]["inference_ms"] >= 0
    [line] = logged(capsys, "prediction_completed")
    assert (line["outcome"], line["device"], line["log_class"]) == ("success", scorer.DEVICE, "operational")
    assert (line["request_id"], line["input_count"], line["success_count"], line["unscored_count"]) == ("req-1", 3, 1, 2)
    assert {"download_ms", "decode_ms", "inference_ms", "latency_ms"} <= set(line)
    assert line["download_mb"] == round(len(png(255)) / 1e6, 2)                 # one tile, cell a's


@pytest.mark.parametrize("cells", [[], ["a"] * (main.MAX_CELLS + 1)])
def test_predict_refuses_an_empty_or_too_large_batch(cells):
    assert client.post("/predict", json={"h3_indices": cells}).status_code == 422


def test_a_failed_prediction_is_logged_and_answered_with_500(monkeypatch, capsys):
    def broken(cells, timings):
        raise RuntimeError("the GPU fell over")
    monkeypatch.setattr(scorer, "score_cells", broken)
    response = TestClient(main.app, raise_server_exceptions=False).post("/predict", json={"h3_indices": ["a"]})
    assert response.status_code == 500
    [line] = logged(capsys, "prediction_failed")
    assert (line["severity"], line["error_type"]) == ("ERROR", "RuntimeError")


def test_one_uploaded_tile_gets_all_15_scores():
    response = client.post("/predict_image", files={"file": ("tile.png", png(255), "image/png")})
    assert response.status_code == 200 and response.json()["scores"] == {target: 1.0 for target in TARGETS}
