"""Answer generation is independent of retrieval and the public API schema."""
from typing import Protocol

from rag.indexing import llm_client
from google.genai import types
from rag.logging import generation_tokens, llm_request
from rag.settings import GENERATIVE_MODEL, CHAT_SYSTEM_INSTRUCTION, NO_ROUTE_INSTRUCTION, generator_name


class AnswerGenerator(Protocol):
    # no_route is set when the rider has not ticked a route yet (see settings.NO_ROUTE_INSTRUCTION)
    def generate(self, question: str, results: dict, no_route: bool = False) -> str: ...


class BaseGeminiGenerator:
    def __init__(self, online=False):
        self.online = online

    def generate(self, question: str, results: dict, no_route: bool = False) -> str:
        return answer_from_results(question, results, client_factory=(lambda: llm_client(online=True)) if self.online else None,
                                   no_route=no_route)


class FineTunedGenerator:
    def __init__(self):
        raise NotImplementedError(
            "RAG_GENERATOR=finetuned is not implemented. Configure RAG_GENERATOR=base."
        )

    def generate(self, question: str, results: dict, no_route: bool = False) -> str:
        raise NotImplementedError("Connect the future fine-tuned model endpoint here.")


def get_generator(online=False) -> AnswerGenerator:
    name = generator_name()
    if name == "base":
        return BaseGeminiGenerator(online=online)
    if name == "finetuned":
        return FineTunedGenerator()
    raise ValueError(f"Unknown RAG_GENERATOR: {name}")


def answer_from_results(question, results, *, client_factory=None, no_route=False):
    """Answer from already retrieved passages, for both the CLI and the API. no_route adds NO_ROUTE_INSTRUCTION."""
    passages = []
    for document, metadata in zip(results["documents"][0], results["metadatas"][0]):
        if not document or not document.strip():
            continue
        metadata = metadata or {}
        # Keep source scope available to the model without requiring displayed citations.
        context = "\n".join(
            f"{key}: {metadata[key]}"
            for key in ("title", "section", "region", "jurisdiction", "scope_note")
            if metadata.get(key)
        )
        passages.append(f"{context}\n{document}".strip())
    if not passages:
        return "The knowledge base did not return enough information to answer this question."
    context = "\n\n---\n\n".join(passages)
    prompt = f"Question:\n{question}\n\nReference passages:\n{context}"
    client = client_factory() if client_factory is not None else llm_client()
    with llm_request("rag_answer", GENERATIVE_MODEL) as used:
        response = client.models.generate_content(
            model=GENERATIVE_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=CHAT_SYSTEM_INSTRUCTION + NO_ROUTE_INSTRUCTION if no_route else CHAT_SYSTEM_INSTRUCTION,
                temperature=0.3,
                max_output_tokens=1000,
            ),
        )
        used(generation_tokens(response))
    if not response.text or not response.text.strip():
        raise RuntimeError("Gemini returned no answer text. Check model access or retry.")
    return response.text.strip()
