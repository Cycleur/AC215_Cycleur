"""Request metadata and single-line operational logs; no payloads, credentials or user identity.
Usage of routing, the model and Gemini: api/usage.py. User analytics never pass through here (docs/privacy-analytics.md)."""
import json
import time
import uuid
from contextvars import ContextVar

from starlette.datastructures import Headers, MutableHeaders

request_context = ContextVar("request_context", default=None)


def log_event(event, message, severity="INFO", **fields):
    context = request_context.get() or {}
    print(json.dumps({"severity": severity, "message": message, "service": "api-service", "log_class": "operational",
                      "event": event, "request_id": context.get("request_id"),
                      "trace_id": context.get("trace_id"), **fields}), flush=True)


def record_fields(**fields):
    context = request_context.get()
    if context is not None:
        context.update(fields)


def downstream_headers():
    context = request_context.get() or {}
    return {"X-Request-ID": context["request_id"]} if context.get("request_id") else {}


def _path(scope):
    """The endpoint's template (/rides/{ride_id}), so no ride, photo or question ID gets into the logs."""
    return getattr(scope.get("route"), "path_format", None) or scope["path"]


def _outcome(status, context, finished):
    """success | cancelled (the client went away) | timeout | client_error | server_error. A stream that failed after its
    HTTP status was sent counts by the status in its error event."""
    if not finished and (context.get("error_type") in (None, "ClientDisconnect")):
        return "cancelled"
    status = max(status, context.get("stream_status_code") or 0)
    if status >= 400:
        return "timeout" if status == 504 else "server_error" if status >= 500 else "client_error"
    return "server_error" if "error_type" in context else "success"


class RequestLoggingMiddleware:
    """Wrap the complete ASGI response, including streamed bodies and their workers."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        trace_id = headers.get("x-cloud-trace-context", "").split("/")[0]
        if len(trace_id) != 32 or any(c not in "0123456789abcdef" for c in trace_id.lower()):
            trace_id = None
        context = {"request_id": headers.get("x-request-id") or uuid.uuid4().hex, "trace_id": trace_id}
        token = request_context.set(context)
        started, status, finished = time.perf_counter(), 500, False

        async def send_response(message):
            nonlocal status, finished
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = context["request_id"]
            await send(message)
            finished = finished or (message["type"] == "http.response.body" and not message.get("more_body", False))

        try:
            await self.app(scope, receive, send_response)
        except Exception as error:
            context["error_type"] = type(error).__name__
            raise
        finally:
            try:
                failed = status >= 400 or "error_type" in context
                route = scope["path"] == "/route" or scope["path"].startswith("/route/")
                event = "route_failed" if route and failed else "route_completed" if route else "request_failed" if failed else "request_completed"
                fields = {k: context[k] for k in ("region", "score_source", "cell_count", "cells_precomputed", "cells_cached",
                                                 "model_batch_count", "route_count", "used_fallback", "timings_ms",
                                                 "error_type", "error_code", "stream_status_code", "prepare_reused",
                                                 "scored_share", "too_few_scores", "graph_tiles_read", "graph_read_ms",
                                                 "cell_tiles_read", "cell_read_ms", "score_tiles_read", "score_read_ms", "place_source",
                                                 "cpu_ms", "llm_calls", "llm_prompt_tokens", "llm_output_tokens", "model_cells",
                                                 "model_compute_ms") if k in context}
                log_event(event, "Route request completed" if route and not failed else "Request failed" if failed else "Request completed",
                          severity="ERROR" if failed else "INFO", http_method=scope["method"],
                          http_path=_path(scope), status_code=status, outcome=_outcome(status, context, finished),
                          latency_ms=round((time.perf_counter() - started) * 1000, 2), **fields)
            finally:
                request_context.reset(token)
