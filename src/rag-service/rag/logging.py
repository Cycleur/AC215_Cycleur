"""Request-local operational metadata; never include questions or generated text."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import time

request_context = ContextVar("rag_request_context", default=None)


def log_event(event, message, severity="INFO", **fields):
    context = request_context.get() or {}
    print(json.dumps({"severity": severity, "message": message, "service": "rag-service", "log_class": "operational", "event": event,
                      "request_id": context.get("request_id"), "trace_id": context.get("trace_id"), **fields}), flush=True)


def record_fields(**fields):
    context = request_context.get()
    if context is not None:
        context.update(fields)


def _outcome(error):
    code = getattr(error, "code", None)
    if error is None:
        return "success"
    if code in (408, 504) or isinstance(error, TimeoutError) or "Timeout" in type(error).__name__:
        return "timeout"
    return "rate_limited" if code == 429 else "error"


@contextmanager
def llm_request(operation, model):
    """One llm_request line around one Gemini call, the same fields as the API's (api/usage.py). The caller passes the token
    counts it was given to the yielded function. Only for calls made for a request: indexing the library offline logs nothing."""
    counts, error, started = {}, None, time.perf_counter()
    try:
        yield counts.update
    except Exception as failure:
        error = failure
        raise
    finally:
        if request_context.get() is not None:
            log_event("llm_request", "Gemini request finished", severity="INFO" if error is None else "WARNING",
                      operation=operation, provider="vertex_ai", model=model, outcome=_outcome(error),
                      error_type=type(error).__name__ if error else None,
                      latency_ms=round((time.perf_counter() - started) * 1000, 2), **counts)


def generation_tokens(response):
    usage = getattr(response, "usage_metadata", None)
    return {"prompt_tokens": getattr(usage, "prompt_token_count", None),
            "output_tokens": getattr(usage, "candidates_token_count", None),
            "thinking_tokens": getattr(usage, "thoughts_token_count", None),
            "cached_tokens": getattr(usage, "cached_content_token_count", None)}


def embedding_tokens(response):
    statistics = [getattr(e, "statistics", None) for e in getattr(response, "embeddings", None) or []]
    counts = [count for s in statistics if (count := getattr(s, "token_count", None)) is not None]
    return {"prompt_tokens": int(sum(counts)) if counts else None}
