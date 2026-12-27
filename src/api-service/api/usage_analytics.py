"""Consent-based usage analytics from the server: what a rider's own route and advisor requests cost, under their random
analytics ID. Kept apart from the operational logs (api/usage.py): it is stored in Firestore, where one rider's records can be
erased, and never printed. The browser cannot send or switch it on: consent and the ID are read again from users/{uid} for
every record, in the transaction that writes it, so nothing is written after a withdrawal."""
import time
import uuid
from datetime import datetime, timedelta, timezone

from google.cloud.firestore_v1.base_query import FieldFilter
from starlette.concurrency import run_in_threadpool

from api import privacy_store, ride_store as store
from api.logging import _outcome, _path, log_event, request_context

USAGE = "analytics_usage"
KEEP_DAYS = 60                  # Firestore deletes a record at `expires_at` once the TTL policy is on (docs/privacy-analytics.md)
# Only these requests are recorded, by the endpoint's template; the value is all that says what was asked for
FEATURES = {"/route/plan": "route_plan", "/route/prescore": "route_prescore", "/route/stream": "route_generate", "/route": "route_generate",
            "/route/refine": "route_refine", "/advisor/chat": "assistant", "/rag/chat": "assistant_knowledge"}
# Totals from the request's context (api/usage.py). Whole numbers: no text, place or ID can be in them.
AMOUNTS = ("llm_calls", "llm_prompt_tokens", "llm_output_tokens", "model_cells", "model_compute_ms", "cpu_ms")


def record(uid, feature, outcome, latency_ms, amounts):
    """Store one request if this rider allows analytics now. True if it was stored. No request ID is kept: it would join the
    rider's record to the operational logs, which are kept whether or not they agree."""
    now = datetime.now(timezone.utc)
    ref = store.client().collection(USAGE).document(uuid.uuid4().hex)

    def write(transaction):
        snapshot = store._user(uid).get(transaction=transaction)
        user = (snapshot.to_dict() or {}) if snapshot.exists else {}
        analytics_id = privacy_store.allowed_id(user)
        if not analytics_id:
            return False
        transaction.set(ref, {"analytics_id": analytics_id, "feature": feature, "outcome": outcome, "latency_ms": round(latency_ms),
                              **{k: round(amounts[k]) for k in AMOUNTS if isinstance(amounts.get(k), (int, float))},
                              "at": now, "expires_at": now + timedelta(days=KEEP_DAYS)})
        return True
    return store._transaction(write)


def of(analytics_id):
    return store.client().collection(USAGE).where(filter=FieldFilter("analytics_id", "==", analytics_id))


def erase(analytics_id):
    while documents := list(of(analytics_id).limit(200).stream()):
        batch = store.client().batch()
        for document in documents:
            batch.delete(document.reference)
        batch.commit()


class UsageAnalyticsMiddleware:
    """Records a request once its answer has been sent, so the rider does not wait for it. Runs inside RequestLoggingMiddleware,
    whose context holds the totals. A failure here is logged by type and never reaches the rider."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] not in FEATURES:
            return await self.app(scope, receive, send)
        started, status, finished = time.perf_counter(), 500, False

        async def watch(message):
            nonlocal status, finished
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            finished = finished or (message["type"] == "http.response.body" and not message.get("more_body", False))

        try:
            await self.app(scope, receive, watch)
        finally:
            uid = ((scope.get("state") or {}).get("user") or {}).get("uid")     # set by require_user from the verified token
            feature = FEATURES.get(_path(scope))
            if uid and feature:
                context = dict(request_context.get() or {})
                latency = (time.perf_counter() - started) * 1000
                try:
                    await run_in_threadpool(record, uid, feature, _outcome(status, context, finished), latency, context)
                except Exception as error:
                    log_event("usage_analytics_failed", "A usage record was not stored", severity="WARNING", error_type=type(error).__name__)
