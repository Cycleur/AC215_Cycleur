"""What a tool is. The model sees only `declaration`; the application runs `run` and decides what the rider sees.

Location, time and route geometry come from the request (ToolContext), never from the model's arguments."""
from collections.abc import Callable
from dataclasses import dataclass, field

from google.genai import types

from api.advisor.schemas import ChatRequest


@dataclass
class ToolContext:
    request: ChatRequest
    deadline: float                       # time.monotonic() value at which the whole turn ends


@dataclass
class ToolResult:
    data: dict                            # what the model gets back
    summary: str                          # the finished "Thinking" line (<= 160 chars)
    scores: list = field(default_factory=list)    # [[label, value]] shown under the line, also the facts advice may quote
    sources: list = field(default_factory=list)   # RAG sources for the answer
    note: str = ""
    ok: bool = True
    shown: list = field(default_factory=list)     # the part of `scores` the page shows, when not all of it
    proposal: dict | None = None                  # a riding habit the rider is asked whether to keep
    overlay: dict | None = None                   # what the page can colour the route with (traffic)
    words: dict | None = None                     # the figures in plain words, which ride advice says instead
    said: str = ""                                # those words as one sentence, when the advice cannot word them

    @property
    def display(self) -> list:
        return self.shown or self.scores

    @classmethod
    def failed(cls, code: str, message: str, summary: str):
        return cls(data={"error": {"code": code, "message": message}}, summary=summary, note=message, ok=False)


@dataclass
class Tool:
    declaration: types.FunctionDeclaration
    run: Callable[[dict, ToolContext], ToolResult]
    key: str                              # id of its "Thinking" line
    starting: str                         # text of the line while it runs
    timeout_s: float = 10
    topic: str | None = None              # "weather" | "sunset" | "elevation": part of ride advice

    @property
    def name(self) -> str:
        return self.declaration.name
