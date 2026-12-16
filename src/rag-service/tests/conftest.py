import pytest

from rag import retrieval


@pytest.fixture(autouse=True)
def fresh_chroma_client():
    """Reset the shared Chroma client around each test so stand-ins do not leak between tests."""
    retrieval.forget_shared_client()
    yield
    retrieval.forget_shared_client()
