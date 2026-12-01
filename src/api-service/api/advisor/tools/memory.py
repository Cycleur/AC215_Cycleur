"""Suggest that a riding habit be remembered. The tool saves nothing: the proposal goes out with the answer, the page shows
it on a card, and it is kept only when the rider taps Remember (api/memory_store.py)."""
import re
from typing import get_args

from google.genai import types
from pydantic import ValidationError

from api.advisor.schemas import Memory, MemoryKind
from api.advisor.tools import Tool, ToolContext, ToolResult

NAME = "remember_preference"
SPEED_IN_TEXT = re.compile(r"(\d+(?:\.\d+)?)\s*(mph|miles? (?:per|an) hour|英里|km/h|kmh|kph|kilomet(?:er|re)s? (?:per|an) hour|公里|千米)", re.I)
KM_PER_MILE = 1.609344


def speed_in(text: str) -> float | None:
    """The usual speed written in the sentence, in km/h; None unless exactly one speed with its unit is there."""
    found = SPEED_IN_TEXT.findall(text)
    if len(found) != 1:
        return None
    number, unit = found[0]
    miles = unit.lower().startswith(("mph", "mile")) or unit == "英里"
    return round(float(number) * (KM_PER_MILE if miles else 1), 1)


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        kind, text = args.get("kind"), " ".join(str(args.get("text") or "").split())
        speed = (args.get("speed_kmh") or speed_in(text)) if kind == "speed" else None
        memory = Memory(kind=kind, text=text, speed_kmh=speed)
        if memory.kind == "speed" and memory.speed_kmh is None:
            raise ValueError("a speed needs speed_kmh")
    except (ValidationError, ValueError):
        return ToolResult.failed("invalid", "That cannot be remembered, so there is no card or button: do not mention "
                                            "Remember or saving", "Nothing to remember there.")
    known = any((m.kind == "speed" == memory.kind and m.speed_kmh == memory.speed_kmh)
                or (m.kind == memory.kind and m.text.casefold() == memory.text.casefold()) for m in ctx.request.memories)
    if known:
        return ToolResult(
            data={"status": "already_remembered",
                  "note": "This is kept already, so there is no card and no button: do not mention Remember or saving. At most "
                          "say you have it in mind. Write your answer in the same language as the rider's latest message."},
            summary="Already remembered.")
    return ToolResult(
        data={"status": "waiting_for_the_rider",
              "note": "Nothing is saved: do not say you noted, recorded or remembered it. Say they can keep it with the "
                      "button labelled \"Remember\" under your answer (keep that English word; do not draw the button). "
                      "Write your answer in the same language as the rider's latest message, whatever language this note is in."},
        summary="Suggested something to remember.", proposal=memory.model_dump(exclude_none=True))


tool = Tool(
    declaration=types.FunctionDeclaration(
        name=NAME,
        description="Offer to remember a lasting riding habit the rider just told you, for later rides: their usual speed, "
                    "how they feel the cold, how they like hills, their bike, or their experience. One call per habit. It saves "
                    "nothing by itself: the rider decides. Call it even for a mild, passing remark such as 'I get a bit cold' or "
                    "'我有点怕冷', and alongside other tools. Not for remarks about today's weather or mood ('今天好冷啊'), and never "
                    "for health, addresses or places, or plans for one ride.",
        parameters={"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(get_args(MemoryKind))},
            "text": {"type": "string", "description": "The habit as one short sentence in the rider's language, "
                                                      "e.g. 'Usually rides at about 20 km/h.'"},
            "speed_kmh": {"type": "number", "description": "Required for kind 'speed': the usual speed converted to km/h."},
        }, "required": ["kind", "text"]}),
    run=_run, key="memory", starting="Noting how you ride…", timeout_s=5)
