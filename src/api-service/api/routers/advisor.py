"""POST /advisor/chat: the ride advisor, answered as newline-delimited JSON events (written by advisor/loop.py)."""
import json
import queue
import threading
from contextvars import copy_context

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from api.advisor import loop
from api.advisor.model import default_model
from api.advisor.schemas import ChatRequest
from api.advisor.tools import elevation, rag, sunset, weather
from api.logging import log_event, record_fields

router = APIRouter(prefix="/advisor", tags=["advisor"])

TOOLS = [rag.tool, weather.tool, sunset.tool, elevation.tool]


def _events(request: ChatRequest):
    """Run the loop in a thread and yield each event as a line, the same way routing.stream does."""
    events: queue.Queue = queue.Queue()

    def work():
        try:
            events.put(loop.run(request, default_model(), TOOLS, events.put))
        except loop.AdvisorTimeout as error:
            record_fields(error_type=type(error).__name__, stream_status_code=504)
            events.put({"type": "error", "status": 504, "detail": str(error)})
        except Exception as error:     # the HTTP status is already sent, so the failure travels as an event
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
def chat(request: ChatRequest):
    return StreamingResponse(_events(request), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
