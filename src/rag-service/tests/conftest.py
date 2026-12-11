import pytest

from rag import retrieval


@pytest.fixture(autouse=True)
def fresh_chroma_client():
    """Each test starts without the process's shared Chroma client (rag/retrieval.py), so stand-ins do not leak across."""
    retrieval.forget_shared_client()
    yield
    retrieval.forget_shared_client()
