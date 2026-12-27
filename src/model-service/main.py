"""
Model service API on Cloud Run, called by api-service for scores. The scoring itself is in scorer.py.
Locally, open http://localhost:8080/docs to try the endpoints in the browser.

    GET  /health          readiness, and which model is loaded
    POST /predict         H3 cells in, 15 scores per cell out; the tiles come from the bucket
    POST /predict_image   one uploaded 256x256 aerial PNG in, 15 scores out, for testing
"""
import json
import sys
import time
from collections import Counter
from threading import Lock

from fastapi import FastAPI, Request, UploadFile
from pydantic import BaseModel, Field

import scorer    # loads the model and the cell index once, at import

# Max cells per request. api-service splits bigger areas into parts and sends them concurrently.
MAX_CELLS = 2000

app = FastAPI(title="GreenPath model service")

_log_lock = Lock()


def _log_event(fields):
    # print() can write its newline separately; concurrent requests must emit a whole record together.
    line = json.dumps(fields) + "\n"
    with _log_lock:
        sys.stdout.write(line)
        sys.stdout.flush()


# Body of /predict: {"h3_indices": ["8a2802374807fff", ...]}, resolution-10 H3 ids
class PredictRequest(BaseModel):
    h3_indices: list[str] = Field(min_length=1, max_length=MAX_CELLS)


# Readiness check for Cloud Run and --test. It also names the model, to confirm what is deployed.
@app.get("/health")
def health():
    return {"status": "ok", "run_id": scorer.RUN_ID, "training_id": scorer.TRAINING_ID,
            "targets": scorer.TARGETS, "cells": len(scorer.INDEX), "image_format": scorer.IMAGE_FORMAT, "device": scorer.DEVICE}


# Cells in, scores out: {"run_id", "results": [{"h3_index", "status", "scores"}, ...], "usage"}, results in request order
@app.post("/predict")
def predict(req: PredictRequest, request: Request):
    t0 = time.perf_counter()
    timings = {}
    fields = {"service": "model-service", "log_class": "operational", "request_id": request.headers.get("x-request-id"), "trace_id": None,
              "model_run_id": scorer.RUN_ID, "training_id": scorer.TRAINING_ID, "device": scorer.DEVICE,
              "input_count": len(req.h3_indices)}
    try:
        results = scorer.score_cells(req.h3_indices, timings)
    except Exception as error:
        _log_event({**fields, "severity": "ERROR", "message": "Prediction failed", "event": "prediction_failed",
                          "outcome": "error", "error_type": type(error).__name__, "status_code": 500,
                          "latency_ms": round((time.perf_counter() - t0) * 1000, 2)})
        raise
    # One JSON log line per request. Cloud Logging indexes the fields, e.g. to find requests with many unusable tiles.
    counts = Counter(r["status"] for r in results)
    unscored_count = len(results) - counts["ok"]
    fields.update({f"{name}_ms": round(timings[key] * 1000, 2)
                   for key, name in (("download", "download"), ("decode", "decode"), ("model", "inference")) if key in timings})
    if "download_bytes" in timings:
        fields["download_mb"] = round(timings["download_bytes"] / 1e6, 2)
    _log_event({**fields, "severity": "INFO", "message": "Prediction completed", "event": "prediction_completed", "outcome": "success",
                      "success_count": counts["ok"], "unavailable_count": unscored_count,
                      "unscored_count": unscored_count, "unscored_share": unscored_count / fields["input_count"],
                      "latency_ms": round((time.perf_counter() - t0) * 1000, 2)})
    # usage: what this batch cost, for the API's own model_inference log line
    return {"run_id": scorer.RUN_ID, "results": results,
            "usage": {"device": scorer.DEVICE, "inference_ms": round(timings.get("model", 0) * 1000, 2)}}


# For testing: score one uploaded image, bypassing the cell index
@app.post("/predict_image")
def predict_image(file: UploadFile):
    return {"run_id": scorer.RUN_ID, "scores": scorer.score_images([file.file.read()])[0]}
