"""llm_request lines: token counts and outcome of each Gemini call, never the question, and only while serving a request."""
import json
from types import SimpleNamespace

import pytest

from rag import generators, indexing
from rag.logging import request_context
from rag.settings import EMBEDDING_DIMENSION

RESULTS = {"documents": [["Ride on the right."]], "metadatas": [[{"title": "Guide"}]], "ids": [["1"]], "distances": [[0.1]]}


@pytest.fixture
def serving():
    token = request_context.set({"request_id": "request-1"})
    yield
    request_context.reset(token)


def client(**calls):
    return SimpleNamespace(models=SimpleNamespace(**calls))


def lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_an_answer_logs_its_tokens_and_not_its_words(serving, capsys):
    usage = SimpleNamespace(prompt_token_count=200, candidates_token_count=40, thoughts_token_count=None, cached_content_token_count=None)
    fake = client(generate_content=lambda **kw: SimpleNamespace(text="SECRET ANSWER", usage_metadata=usage))
    assert generators.answer_from_results("SECRET QUESTION", RESULTS, client_factory=lambda: fake) == "SECRET ANSWER"
    [line] = lines(capsys)
    assert (line["event"], line["operation"], line["outcome"], line["request_id"]) == ("llm_request", "rag_answer", "success", "request-1")
    assert (line["prompt_tokens"], line["output_tokens"]) == (200, 40) and "SECRET" not in json.dumps(line)


def test_an_embedding_logs_the_tokens_vertex_counted(serving, capsys):
    vector = SimpleNamespace(values=[1.0] * EMBEDDING_DIMENSION, statistics=SimpleNamespace(token_count=7.0))
    indexing.generate_embeddings(["SECRET"], "RETRIEVAL_QUERY", client=client(embed_content=lambda **kw: SimpleNamespace(embeddings=[vector])))
    [line] = lines(capsys)
    assert (line["operation"], line["prompt_tokens"], line["outcome"]) == ("rag_embedding", 7, "success") and "SECRET" not in json.dumps(line)


def test_a_failure_is_logged_with_its_kind(serving, capsys):
    def slow(**kw):
        raise TimeoutError("SECRET")
    with pytest.raises(TimeoutError):
        generators.answer_from_results("question", RESULTS, client_factory=lambda: client(generate_content=slow))
    [line] = lines(capsys)
    assert (line["outcome"], line["error_type"], line["severity"]) == ("timeout", "TimeoutError", "WARNING") and "SECRET" not in json.dumps(line)


def test_building_the_library_offline_logs_nothing(capsys):
    vector = SimpleNamespace(values=[1.0] * EMBEDDING_DIMENSION)
    indexing.generate_embeddings(["one", "two"], "RETRIEVAL_DOCUMENT", client=client(embed_content=lambda **kw: SimpleNamespace(embeddings=[vector])))
    assert capsys.readouterr().out == ""
