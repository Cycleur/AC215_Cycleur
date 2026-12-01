"""The cycling knowledge tool an agent can call (rag/agent_tools.py), with a stand-in retriever: no Chroma, no Gemini."""
from types import SimpleNamespace

import pytest

from rag import agent_tools

FOUND = {"ids": [["chunk-1"]], "documents": [["Ride with lights after dark."]],
         "metadatas": [[{"title": "Night riding", "region": "MA"}]], "distances": [[0.2]]}


def retriever(calls):
    """A stand-in for Chroma that records what it was asked."""
    def retrieve(method, question, n_results):
        calls.append((method, question, n_results))
        return FOUND
    return retrieve


def test_the_declaration_needs_a_question():
    declaration = agent_tools.cycling_knowledge_tool.function_declarations[0]
    assert declaration.name == "search_cycling_knowledge" and declaration.parameters.required == ["question"]


def test_a_search_returns_the_passages_with_their_sources():
    calls = []
    result = agent_tools.search_cycling_knowledge("  Lights at night? ", 3, retriever=retriever(calls))
    assert calls == [(agent_tools.CHUNK_TYPE, "Lights at night?", 3)]
    assert result == {"question": "Lights at night?", "sources": [
        {"chunk_id": "chunk-1", "text": "Ride with lights after dark.", "distance": 0.2,
         "metadata": {"title": "Night riding", "region": "MA"}}]}


def test_by_default_it_asks_chroma_once_without_long_retries(monkeypatch):
    options = {}

    def retrieve(method, question, n_results, **kwargs):
        options.update(kwargs)
        return FOUND
    monkeypatch.setattr(agent_tools, "retrieve", retrieve)
    agent_tools.search_cycling_knowledge("Lights?")
    assert options == {"max_attempts": 1, "max_retries": 0, "online": True}


@pytest.mark.parametrize("name,arguments,code", [
    ("delete_everything", {"question": "x"}, "unknown_tool"),
    ("search_cycling_knowledge", ["not", "an", "object"], "invalid_arguments"),
    ("search_cycling_knowledge", {"question": "  "}, "invalid_arguments"),
    ("search_cycling_knowledge", {"question": "x", "n_results": 11}, "invalid_arguments"),
    ("search_cycling_knowledge", {"question": "x", "extra": 1}, "invalid_arguments"),
])
def test_bad_calls_become_error_results(name, arguments, code):
    calls = []
    assert agent_tools.execute_tool(name, arguments, retriever=retriever(calls))["error"]["code"] == code
    assert calls == []


def test_a_failing_knowledge_base_is_reported_without_its_details():
    def broken(*args):
        raise ConnectionError("chroma at 10.0.0.5 refused the token abc")
    result = agent_tools.execute_tool("search_cycling_knowledge", {"question": "x"}, retriever=broken)
    assert result == {"error": {"code": "retrieval_failed", "message": "Cycling knowledge is unavailable"}}


def test_model_calls_become_function_responses_with_their_ids():
    calls = [SimpleNamespace(name="search_cycling_knowledge", args={"question": "Lights?"}, id="call-1"),
             SimpleNamespace(name=None, args={}, id="call-2")]
    responses = [part.function_response for part in agent_tools.execute_function_calls(calls, retriever=retriever([]))]
    assert [(r.name, r.id) for r in responses] == [("search_cycling_knowledge", "call-1"), ("unknown_tool", "call-2")]
    assert responses[0].response["sources"][0]["chunk_id"] == "chunk-1"
    assert responses[1].response["error"]["code"] == "unknown_tool"
