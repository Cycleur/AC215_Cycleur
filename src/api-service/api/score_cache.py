"""Scores of cells already predicted, shared by all requests of this process.

A cell's scores depend only on the model and its aerial image, never on the rider's words, so one prediction serves every
description and every pair of points that covers the cell. A cell being predicted for one request is not sent again by
another: the second one waits for it. Entries expire after TTL_S, and all of them are dropped when the Model Service
answers with another model (run_id). Live scores (score_source "live") skip it: they always come from the Model Service."""
import queue
import threading
import time
from contextvars import copy_context

from api import model_client
from api.logging import record_fields
from api.schemas import Tile, TileScore

TTL_S = 6 * 3600
MAX_CELLS = 100_000
FORWARD = 20            # cells waited for are reported in groups of this size

_lock = threading.Lock()
_done: dict[str, tuple[TileScore, float]] = {}     # cell -> (prediction, when it stops being used)
_pending: dict[str, threading.Event] = {}          # cells some request is predicting right now
_run_id: list = [None]


def clear() -> None:
    with _lock:
        _done.clear()
        _pending.clear()
        _run_id[0] = None


def _fresh(cell: str, now: float) -> TileScore | None:
    found = _done.get(cell)
    return found[0] if found and found[1] > now else None


def _store(rows: list[TileScore]) -> None:
    now = time.monotonic()
    with _lock:
        run_id = model_client.last_run_id
        if run_id != _run_id[0]:
            _done.clear()
            _run_id[0] = run_id
        if len(_done) + len(rows) > MAX_CELLS:
            _done.clear()
        for row in rows:
            _done[row.h3_index] = (row, now + TTL_S)
            event = _pending.pop(row.h3_index, None)
            if event:
                event.set()


def _release(cells: list[str]) -> None:
    """Give up cells that were not predicted (an error), so a waiting request can ask for them itself."""
    with _lock:
        for cell in cells:
            event = _pending.pop(cell, None)
            if event:
                event.set()


def _request(cells: list[str], cached: list[TileScore], report) -> None:
    """Predict `cells` (claimed by the caller), storing each batch as it arrives. report(rows) is called from this thread,
    for the cached rows too, and only after the Model Service has been asked: reporting may block (the page's colours
    wait for Gemini)."""
    batches: queue.Queue = queue.Queue()

    def work():
        try:
            reported: set = set()

            def on_batch(rows):
                _store(rows)
                reported.update(row.h3_index for row in rows)
                batches.put(rows)

            rows = model_client.predict([Tile(h3_index=c) for c in cells], on_batch)
            rest = [row for row in rows if row.h3_index not in reported]     # a client that does not report batches
            if rest:
                _store(rest)
                batches.put(rest)
            batches.put(None)
        except BaseException as error:
            batches.put(error)

    thread = threading.Thread(target=copy_context().run, args=(work,), daemon=True)
    thread.start()
    try:
        if cached:
            report(cached)
        while (item := batches.get()) is not None:
            if isinstance(item, BaseException):
                raise item
            report(item)
    finally:
        thread.join()
        _release(cells)


def predict(cell_ids: list[str], on_batch=None, ready=(), cache: bool = True) -> list[TileScore]:
    """Predictions for the cells, in the same order. on_batch(rows), called from this thread, reports them as they become
    available: `ready` first (rows known in advance: a region's precomputed scores), then the cached ones, then each
    batch of the Model Service. cache=False (live scores): every other cell goes to the Model Service now, and nothing is
    read from or kept in the cache."""
    report = on_batch or (lambda rows: None)
    cells = list(dict.fromkeys(cell_ids))
    got: dict[str, TileScore] = {row.h3_index: row for row in ready}
    record_fields(cells_precomputed=len(got))
    if got:
        report(list(got.values()))

    def take(rows):
        got.update((row.h3_index, row) for row in rows)
        report(rows)

    if not cache:
        if missing := [c for c in cells if c not in got]:
            rows = model_client.predict([Tile(h3_index=c) for c in missing], take)
            if rest := [row for row in rows if row.h3_index not in got]:     # a client that does not report batches
                take(rest)
        return [got[c] for c in cell_ids]

    first = True
    while missing := [c for c in cells if c not in got]:
        now = time.monotonic()
        with _lock:
            cached = [row for c in missing if (row := _fresh(c, now))]
            known = {row.h3_index for row in cached}
            waiting = {c: _pending[c] for c in missing if c not in known and c in _pending}
            mine = [c for c in missing if c not in known and c not in waiting]
            for cell in mine:
                _pending[cell] = threading.Event()
        if first:
            record_fields(cells_cached=len(cached))
            first = False
        if mine:
            _request(mine, cached, take)
        elif cached:
            take(cached)
        group = []
        for cell, event in waiting.items():
            if not event.wait(model_client.REQUEST_TIMEOUT):
                raise model_client.ModelTimeoutError("Model Service prediction timed out")
            with _lock:
                row = _fresh(cell, time.monotonic())
            if row:
                group.append(row)
            if len(group) >= FORWARD:
                take(group)
                group = []
        if group:
            take(group)
    return [got[c] for c in cell_ids]
