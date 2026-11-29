"""Knowledge search: retrieval only, from rag-service's /query. The advisor writes the answer itself.

The tool's name and parameters match rag-service/rag/agent_tools.py (that code runs inside rag-service and needs Chroma, so
it is called over HTTP rather than imported). Passages farther than MAX_DISTANCE are dropped: Chroma returns the closest
passages even when nothing fits."""
import os

import httpx
from google.genai import types

from api.advisor.tools import Tool, ToolContext, ToolResult
from api.logging import downstream_headers, log_event
from api.model_client import auth_headers

# Cosine distance, smaller is closer. Measured on the deployed index (2026-11-27, 5 questions): cycling questions
# 0.18-0.26, unrelated ones 0.32-0.39. To be calibrated with the evaluation set.
DEFAULT_MAX_DISTANCE = 0.30
N_RESULTS = 4
PASSAGE_CHARS = 1200    # per passage given to the model; chunks are at most 1000 (rag-service CHUNK_SIZE), so none is cut
SOURCE_CHARS = 300      # per passage sent back to the page
HTTP_TIMEOUT_S = 28     # an idle rag-service took about 21 s to answer its first request


def max_distance() -> float:
    return float(os.getenv("ADVISOR_RAG_MAX_DISTANCE", DEFAULT_MAX_DISTANCE))


def _fetch(question: str) -> list[dict]:
    base = os.getenv("RAG_SERVICE_URL", "http://rag-api:8001").rstrip("/")
    response = httpx.post(f"{base}/query", json={"question": question, "n_results": N_RESULTS},
                          headers={**auth_headers(base), **downstream_headers()}, timeout=HTTP_TIMEOUT_S)
    response.raise_for_status()
    return response.json()["sources"]


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    question = args.get("question")
    if not isinstance(question, str) or not question.strip():
        return ToolResult.failed("invalid_arguments", "question is required", "The knowledge search had no question.")
    try:
        found = _fetch(question.strip()[:2000])
        close = [s for s in found if s.get("distance") is None or s["distance"] <= max_distance()]
    except Exception as error:      # network, auth, HTTP status or an unexpected body
        log_event("advisor_tool_failed", "Advisor tool failed", severity="WARNING",
                  tool="search_cycling_knowledge", error_type=type(error).__name__)
        return ToolResult.failed("retrieval_failed", "Cycling knowledge is unavailable",
                                 "The cycling knowledge base did not answer.")
    log_event("advisor_retrieval", "Advisor retrieval", found=len(found), kept=len(close),
              closest=round(min((s["distance"] for s in found if s.get("distance") is not None), default=-1), 3))
    if not close:
        return ToolResult(data={"passages": [], "note": "The knowledge base has nothing on this."},
                          summary="Nothing relevant in the cycling knowledge base.")
    passages, sources = [], []
    for source in close:
        meta = source.get("metadata") or {}
        passages.append({"title": meta.get("title"), "publisher": meta.get("publisher"), "section": meta.get("section"),
                         "jurisdiction": meta.get("jurisdiction"), "text": source.get("text", "")[:PASSAGE_CHARS]})
        sources.append({"chunk_id": source.get("chunk_id"), "text": source.get("text", "")[:SOURCE_CHARS],
                        "distance": source.get("distance"),
                        "metadata": {k: meta[k] for k in ("title", "publisher", "source_url", "source_id") if k in meta}})
    count = len(close)
    return ToolResult(data={"passages": passages}, sources=sources,
                      summary=f"Found {count} relevant passage{'s' if count > 1 else ''} in the cycling knowledge base.")


tool = Tool(
    declaration=types.FunctionDeclaration(
        name="search_cycling_knowledge",
        description=(
            "Search a library of cycling documents: traffic laws, safety, hand signals, equipment, technique, health. "
            "Call this before answering any such question, even if you think you know the answer. "
            "Do not use it for facts about the rider's chosen route, the weather, the sunset or the climb."),
        parameters={"type": "object", "properties": {"question": {
            "type": "string", "minLength": 1, "maxLength": 2000,
            "description": "One self-contained search sentence in English, with words like 'it' or 'there' replaced by "
                           "what they mean. Name the place (e.g. Massachusetts) for legal questions."}},
            "required": ["question"]}),
    run=_run, key="knowledge", starting="Searching the cycling knowledge base…", timeout_s=30)
