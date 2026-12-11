"""The advisor's model: one Gemini call per loop turn, with tools. LLM_PROVIDER=mock swaps in an offline stand-in.

api/llm.py stays as it is (one call, JSON out, for preference parsing); the advisor needs several calls and tool calls.
ADVISOR_MODEL (and ADVISOR_LOCATION) choose the advisor's model on their own, for a model tuned to the advisor's way of
speaking; without them it uses GEMINI_MODEL and GEMINI_LOCATION like the rest. Never point GEMINI_MODEL at such a model: the
preference parser, the follow-up and the triage (api/preference_parser.py) must keep the base model's JSON answers.

A tuned model is served from an endpoint of its own, which can be slow at times, fail, or be taken down. So a call to it gets
at most TUNED_TIMEOUT_S; when it fails or takes longer, the base model answers the same call, and the tuned model is skipped
for TUNED_PAUSE_S (so that every turn does not wait for it again). A turn may switch models between two calls: each accepts
the other's turns, thought signatures included (checked both ways on the tuned gemini-3.1-flash-lite, December 2026)."""
import json
import os
import time
from dataclasses import dataclass, field

from google import genai
from google.genai import types

from api.llm import GENERATIVE_MODEL
from api.logging import log_event

MIN_TIMEOUT_S = 10      # Vertex AI rejects shorter server deadlines
# A call to the tuned model normally takes 1-2 s (December 2026); after this long the base model answers instead
TUNED_TIMEOUT_S = float(os.getenv("ADVISOR_TUNED_TIMEOUT_S", "12"))
TUNED_PAUSE_S = float(os.getenv("ADVISOR_TUNED_PAUSE_S", "300"))     # the tuned model is not asked for this long after it failed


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


def base_model() -> tuple[str, str]:
    """(model, location) of the base model: the one the parser uses."""
    return os.getenv("GEMINI_MODEL", GENERATIVE_MODEL), os.getenv("GEMINI_LOCATION", "global")


def advisor_model() -> str:
    """The advisor's model: ADVISOR_MODEL, else the base model (GEMINI_MODEL, else GENERATIVE_MODEL)."""
    return os.getenv("ADVISOR_MODEL") or base_model()[0]


class GeminiModel:
    _clients: dict = {}              # location -> genai.Client
    _tuned_off_until = 0.0           # time.monotonic() before which the tuned model is skipped

    def generate(self, system: str, contents: list, declarations: list, timeout_s: float, schema=None) -> Reply:
        """The tuned model's reply (ADVISOR_MODEL) when it answers within TUNED_TIMEOUT_S, else the base model's."""
        started = time.monotonic()
        tuned = os.getenv("ADVISOR_MODEL")
        base, base_location = base_model()
        if tuned and started >= GeminiModel._tuned_off_until:
            try:
                return self._call(tuned, os.getenv("ADVISOR_LOCATION") or base_location, system, contents, declarations,
                                  min(timeout_s, TUNED_TIMEOUT_S), schema)
            except Exception as error:   # any failure: an error status, a timeout, a lost connection
                GeminiModel._tuned_off_until = time.monotonic() + TUNED_PAUSE_S
                log_event("advisor_model_fallback", "The tuned advisor model failed; the base model answers",
                          severity="WARNING", error_type=type(error).__name__,
                          waited_ms=round((time.monotonic() - started) * 1000), paused_s=TUNED_PAUSE_S)
        return self._call(base, base_location, system, contents, declarations, timeout_s - (time.monotonic() - started), schema)

    def _call(self, model: str, location: str, system: str, contents: list, declarations: list, timeout_s: float,
              schema=None) -> Reply:
        client = GeminiModel._clients.get(location)
        if client is None:
            client = GeminiModel._clients.setdefault(location, genai.Client(
                vertexai=True, project=os.environ["GCP_PROJECT"], location=location))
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
        response = client.models.generate_content(model=model, contents=contents, config=config)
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
