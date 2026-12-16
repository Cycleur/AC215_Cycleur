"""POST /advisor/chat: the ride advisor, answered as newline-delimited JSON events (written by advisor/loop.py)."""
import json
import queue
import threading
import time
from contextvars import copy_context

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.advisor import loop, persistence
from api.advisor.model import default_model
from api.advisor.schemas import StoredChatRequest
from api.auth import require_user
from api.routers.rag import forward
from api.routers.rides import call
from api.advisor.tools import elevation, memory, rag, sunset, traffic, weather
from api.logging import log_event, record_fields

router = APIRouter(prefix="/advisor", tags=["advisor"])

TOOLS = [rag.tool, weather.tool, sunset.tool, elevation.tool, traffic.tool, memory.tool]


def _events(turn):
    """Run the loop in a thread and yield each event as a line, the same way routing.stream does."""
    if "answer" in turn:
        yield json.dumps(turn["answer"], ensure_ascii=False, separators=(",", ":")) + "\n"
        return
    events: queue.Queue = queue.Queue()

    def work():
        started, steps = time.monotonic(), {}
        def emit(event):
            if event["type"] == "step":
                steps[event["key"]] = {k: v for k, v in event.items() if k != "type"}
            events.put(event)
        try:
            if turn["request"] is not None:
                answer = loop.run(turn["request"], default_model(), TOOLS, emit)
            else:
                # No route ticked, so the knowledge base answers; the turn is still saved here. With no_route set, it
                # sends weather, sunset, hill and traffic questions back to the map (rag-service NO_ROUTE_INSTRUCTION).
                reply = forward("/chat", {"question": turn["public"].message, "n_results": 5, "no_route": True})
                answer = {"type": "answer", "text": reply.get("answer"), "sources": reply.get("sources", [])}
            finished = [{**step, "live": False} for step in steps.values()]
            # Persist before reporting success, even if the browser has disconnected.
            events.put(call(persistence.complete, turn, answer, finished, max(1, round(time.monotonic() - started))))
        except loop.AdvisorTimeout as error:
            persistence.fail(turn)
            record_fields(error_type=type(error).__name__, stream_status_code=504)
            events.put({"type": "error", "status": 504, "detail": str(error)})
        except HTTPException as error:
            persistence.fail(turn)
            record_fields(error_type=type(error).__name__, stream_status_code=error.status_code)
            events.put({"type": "error", "status": error.status_code, "detail": error.detail})
        except Exception as error:     # the HTTP status is already sent, so the failure travels as an event
            persistence.fail(turn)
            log_event("advisor_failed", "Advisor turn failed", severity="ERROR", error_type=type(error).__name__)
            record_fields(error_type=type(error).__name__, stream_status_code=502)
            detail = str(error) if isinstance(error, loop.AdvisorError) else "The assistant could not answer. Please try again."
            events.put({"type": "error", "status": 502, "detail": detail})
        finally:
            events.put(None)

    threading.Thread(target=copy_context().run, args=(work,), daemon=True).start()
    while (event := events.get()) is not None:
        yield json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"


@router.post("/chat")
def chat(request: StoredChatRequest, user=Depends(require_user)):
    turn = call(persistence.begin, user["uid"], request)
    return StreamingResponse(_events(turn), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
