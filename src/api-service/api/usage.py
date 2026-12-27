"""Operational usage of routing, model inference and Gemini: one log line per call, and totals on the request's own line.

These lines are the essential operational logs. They say what a request cost and how it ended, never whose it was: no uid,
email, analytics ID, text or place. `_line` drops every field that is not in FIELDS, so nothing else can slip in.
Consent-based user analytics are a separate system (Firebase Analytics, sent by the browser only: docs/privacy-analytics.md),
and nothing here depends on consent or is joined to it."""
import threading
import time
from contextlib import contextmanager

from api.logging import log_event, request_context

FIELDS = {"operation", "provider", "model", "outcome", "error_type", "latency_ms", "prompt_tokens", "output_tokens",
          "thinking_tokens", "cached_tokens", "cell_count", "batch_count", "compute_ms", "device"}
_lock = threading.Lock()                # a request's workers share one context dict
_measuring = threading.local()


def add_fields(**amounts):
    """Add to the running totals of the current request, from any of its threads. None (not reported) adds nothing."""
    context = request_context.get()
    if context is None:
        return
    with _lock:
        for name, amount in amounts.items():
            if amount is not None:
                context[name] = round(context.get(name, 0) + amount, 2)


@contextmanager
def cpu():
    """Add this thread's CPU time inside the block to the request's cpu_ms. Waiting costs nothing; a nested block is part
    of the outer one, so no work is counted twice."""
    if getattr(_measuring, "on", False):
        yield
        return
    _measuring.on, started = True, time.thread_time()
    try:
        yield
    finally:
        _measuring.on = False
        add_fields(cpu_ms=(time.thread_time() - started) * 1000)


def outcome_of(error: BaseException | None) -> str:
    """success | timeout | rate_limited | error"""
    if error is None:
        return "success"
    code = getattr(error, "code", None)
    if code in (408, 504) or isinstance(error, TimeoutError) or "Timeout" in type(error).__name__:
        return "timeout"
    return "rate_limited" if code == 429 else "error"


def _line(event, message, error, **fields):
    fields = {k: v for k, v in fields.items() if k in FIELDS}
    log_event(event, message, severity="INFO" if error is None else "WARNING", outcome=outcome_of(error),
              error_type=type(error).__name__ if error else None, **fields)


@contextmanager
def llm_request(operation: str, model: str):
    """Around one Gemini call. The caller hands the response to the yielded function, which reads its token counts."""
    counts, error, started = {}, None, time.perf_counter()

    def seen(response):
        usage = getattr(response, "usage_metadata", None)
        for name, source in (("prompt_tokens", "prompt_token_count"), ("output_tokens", "candidates_token_count"),
                             ("thinking_tokens", "thoughts_token_count"), ("cached_tokens", "cached_content_token_count")):
            counts[name] = getattr(usage, source, None)

    try:
        yield seen
    except Exception as failure:
        error = failure
        raise
    finally:
        add_fields(llm_calls=1, llm_prompt_tokens=counts.get("prompt_tokens"), llm_output_tokens=counts.get("output_tokens"))
        _line("llm_request", "Gemini request finished", error, operation=operation, provider="vertex_ai", model=model,
              latency_ms=round((time.perf_counter() - started) * 1000, 2), **counts)


@contextmanager
def model_inference(cell_count: int, batch_count: int):
    """Around one ride's predictions. The caller hands each batch's `usage` (Model Service's own compute time and device,
    absent from older versions of it) to the yielded function."""
    seen, error, started = [], None, time.perf_counter()
    try:
        yield seen.append
    except Exception as failure:
        error = failure
        raise
    finally:
        reported = [u for u in list(seen) if isinstance(u, dict) and isinstance(u.get("inference_ms"), (int, float))]
        compute = round(sum(u["inference_ms"] for u in reported), 2) if reported else None
        add_fields(model_cells=cell_count, model_compute_ms=compute)
        _line("model_inference", "Model Service predictions finished", error, operation="predict_cells", provider="model_service",
              cell_count=cell_count, batch_count=batch_count, compute_ms=compute,
              device=next((str(u.get("device"))[:20] for u in reported if u.get("device")), None),
              latency_ms=round((time.perf_counter() - started) * 1000, 2))
