"""Reading from Chroma (rag/retrieval.py) with a stand-in client: retries, missing or mismatched collections, counts."""
import pytest
from chromadb.errors import NotFoundError

from rag import retrieval
from rag.settings import EMBEDDING_DIMENSION, EMBEDDING_MODEL

GOOD = {"embedding_model": EMBEDDING_MODEL, "embedding_dimension": EMBEDDING_DIMENSION, "hnsw:space": "cosine"}


class Collection:
    def __init__(self, count=2, metadata=GOOD):
        self._count, self.metadata = count, metadata

    def count(self):
        return self._count

    def query(self, **asked):
        return {"ids": [["c1"]], "documents": [["Use lights."]], "metadatas": [[{}]], "distances": [[0.1]], "asked": asked}


class Client:
    def __init__(self, collection=None):
        self.collection, self.closed = collection, False

    def get_collection(self, name):
        if self.collection is None:
            raise NotFoundError(name)
        return self.collection

    def close(self):
        self.closed = True


def search(client, n_results=5):
    return retrieval.retrieve("markdown-split", "Lights?", n_results, client_factory=lambda: client,
                              embed_func=lambda texts, task: [[0.5, 0.5]])


def test_connecting_retries_then_gives_up(monkeypatch):
    attempts = []

    def refuse(**settings):
        attempts.append(settings)
        raise ConnectionError("not up yet")
    monkeypatch.setattr(retrieval.chromadb, "HttpClient", refuse)
    monkeypatch.setattr(retrieval.time, "sleep", lambda seconds: None)
    with pytest.raises(ConnectionError):
        retrieval.chroma_client(max_attempts=3)
    assert len(attempts) == 3


def test_a_given_embedder_is_used_and_the_client_is_closed():
    client = Client(Collection(count=2))
    asked = search(client)["asked"]
    assert asked["query_embeddings"] == [[0.5, 0.5]] and asked["n_results"] == 2 and client.closed


def test_a_missing_collection_says_how_to_load_it():
    client = Client()
    with pytest.raises(ValueError, match="--load"):
        search(client)
    assert client.closed


def test_a_collection_from_another_embedding_model_is_refused():
    with pytest.raises(ValueError, match="does not match"):
        search(Client(Collection(metadata={**GOOD, "embedding_model": "another-model"})))


def test_query_logs_only_the_count(monkeypatch, capsys):
    monkeypatch.setattr(retrieval, "retrieve", lambda *args: {"documents": [["secret passage", "another"]]})
    retrieval.query("markdown-split", "PRIVATE QUESTION")
    out = capsys.readouterr().out
    assert '"retrieved_chunk_count": 2' in out and "PRIVATE" not in out and "secret" not in out


def test_the_status_counts_a_good_collection_and_refuses_an_empty_one(monkeypatch):
    collection = Collection(count=7)
    monkeypatch.setattr(retrieval, "chroma_client", lambda max_attempts: Client(collection))
    assert retrieval.collection_status("greenpath-docs-markdown-split") == 7
    collection._count = 0
    with pytest.raises(ValueError, match="empty"):
        retrieval.collection_status("greenpath-docs-markdown-split")


def test_the_readiness_check_and_searches_share_one_client_and_keep_it(monkeypatch):
    # A new client per call leaked memory until the service hit its limit (the readiness check runs every 5 seconds)
    made = []

    def connect(max_attempts):
        made.append(Client(Collection(count=3)))
        return made[-1]
    monkeypatch.setattr(retrieval, "chroma_client", connect)
    for _ in range(100):
        assert retrieval.collection_status("greenpath-docs-markdown-split") == 3
    for _ in range(5):
        retrieval.retrieve("markdown-split", "Lights?", embed_func=lambda texts, task: [[0.5, 0.5]])
    assert len(made) == 1 and not made[0].closed


def test_when_chroma_does_not_answer_the_next_call_connects_again(monkeypatch):
    answers = iter([ConnectionError("not up yet"), Client(Collection(count=4))])

    def connect(max_attempts):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(retrieval, "chroma_client", connect)
    with pytest.raises(ConnectionError):
        retrieval.collection_status("greenpath-docs-markdown-split")
    assert retrieval.collection_status("greenpath-docs-markdown-split") == 4
