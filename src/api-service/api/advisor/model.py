"""The advisor's model: one Gemini call per loop turn, with tools. LLM_PROVIDER=mock swaps in an offline stand-in.

api/llm.py stays as it is (one call, JSON out, for preference parsing); the advisor needs several calls and tool calls.
ADVISOR_MODEL (and ADVISOR_LOCATION) choose the advisor's model on their own, for a model tuned to the advisor's way of
speaking; without them it uses GEMINI_MODEL and GEMINI_LOCATION like the rest. Never point GEMINI_MODEL at such a model: the
preference parser, the follow-up and the triage (api/preference_parser.py) must keep the base model's JSON answers."""
import json
import os
from dataclasses import dataclass, field

from google import genai
from google.genai import types

from api.llm import GENERATIVE_MODEL

MIN_TIMEOUT_S = 10      # Vertex AI rejects shorter server deadlines


@dataclass
class Call:
    name: str
    args: dict
    id: str | None = None


@dataclass
class Reply:
    calls: list[Call] = field(default_factory=list)
    text: str = ""
    content: types.Content | None = None     # the model's own turn, put back unchanged (it carries thought signatures)
    tokens: tuple[int, int] = (0, 0)         # prompt, output


def advisor_model() -> str:
    """The advisor's model: ADVISOR_MODEL, else the one the parser uses (GEMINI_MODEL, else GENERATIVE_MODEL)."""
    return os.getenv("ADVISOR_MODEL") or os.getenv("GEMINI_MODEL", GENERATIVE_MODEL)


class GeminiModel:
    _client = None

    def generate(self, system: str, contents: list, declarations: list, timeout_s: float, schema=None) -> Reply:
        if GeminiModel._client is None:
            GeminiModel._client = genai.Client(vertexai=True, project=os.environ["GCP_PROJECT"],
                                               location=os.getenv("ADVISOR_LOCATION") or os.getenv("GEMINI_LOCATION", "global"))
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.3,
            max_output_tokens=2000,
            http_options=types.HttpOptions(timeout=int(max(MIN_TIMEOUT_S, timeout_s) * 1000)),
            # the application runs the tools, never the SDK
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            response_mime_type="application/json" if schema else None,
            response_schema=schema,
        )
        response = GeminiModel._client.models.generate_content(
            model=advisor_model(), contents=contents, config=config)
        calls = [Call(c.name, dict(c.args or {}), c.id) for c in (response.function_calls or [])]
        usage = response.usage_metadata
        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []
        return Reply(calls=calls,
                     text="".join(p.text for p in parts if p.text and not getattr(p, "thought", False)).strip(),
                     content=candidate.content if candidate else None,
                     tokens=((usage.prompt_token_count or 0), (usage.candidates_token_count or 0)) if usage else (0, 0))


class MockModel:
    """Offline stand-in: calls the first tool once, then answers. It does not understand the question."""

    def generate(self, system, contents, declarations, timeout_s, schema=None) -> Reply:
        if schema:
            text = json.dumps({name: f"Offline test text for {name}." for name in schema.model_fields})
            return Reply(text=text, content=types.Content(role="model", parts=[types.Part(text=text)]))
        asked_before = any(p.function_response for c in contents for p in (c.parts or []))
        if declarations and not asked_before:
            name = declarations[0].name
            args = {"question": contents[-1].parts[-1].text} if "search" in name else {}
            call = types.Part(function_call=types.FunctionCall(name=name, args=args, id="mock-1"))
            return Reply(calls=[Call(name, args, "mock-1")], content=types.Content(role="model", parts=[call]))
        text = "This is the offline test model (LLM_PROVIDER=mock): it does not read your question."
        return Reply(text=text, content=types.Content(role="model", parts=[types.Part(text=text)]))


def default_model():
    return MockModel() if os.getenv("LLM_PROVIDER", "gemini") == "mock" else GeminiModel()
