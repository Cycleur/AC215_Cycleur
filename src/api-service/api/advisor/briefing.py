"""Ride advice: exactly three recommendations (weather, sunset, elevation). The numbers come from the tools, the model only
words them, and every number it writes is checked against the facts it was given. Current traffic, when it was checked,
is not a fourth recommendation: it goes into the summary."""
import json
import re

from google.genai import types
from pydantic import BaseModel, ValidationError

from api.advisor.tools import ToolResult
from api.logging import log_event

TOPICS = ("weather", "sunset", "elevation")
# A "-" counts as a minus sign unless it follows a digit, where it is a range ("6-7")
NUMBER = re.compile(r"(?:(?<![0-9])-)?\d+(?:[.:]\d+)?")
MINUS_SIGNS = str.maketrans({"\u2212": "-", "\uff0d": "-", ",": " "})

INSTRUCTION = """Now answer the rider with ride advice, as JSON.
- "summary": first answer their question overall, judging by the weather, daylight and hills. Preferably no numbers.
  Then, only if the route goes against one-way streets, add one more sentence that warns about it.
- "weather", "sunset", "elevation": one or two sentences each: what that fact means for this rider and what to do.
- Write every field in the same language as the rider's question quoted below (not the language of these instructions).
- Use only numbers written in the facts below, copied exactly (times stay in 24-hour form). Do not convert or compute.
- Plain text only: no [words](# "...") notes; where the tool results have one, use only its words. The figures are
  shown under each recommendation, so say them in words ("cold", "a light breeze", "almost flat") and write as numbers
  only the times of sunset and dark.
- Keep the minus sign of a temperature below zero (write -3 °C, not "3 degrees below zero").
- If a topic is "unavailable", say that you could not check it, without any number."""


TRAFFIC_INSTRUCTION = """
- "traffic" in the facts is the motor traffic right now on the streets beside the route. Add one sentence about it to the
  summary: slow stretches, closures or reports, that it is the traffic now, and, if the data covers only part of the route,
  that the rest is unknown, in words ("much of the route"), not as a percentage. Never call the route clear, quiet or safe
  because of it."""
NO_TRAFFIC_INSTRUCTION = """
- "traffic" is "unavailable": say in one short sentence of the summary that live traffic could not be checked."""


class Advice(BaseModel):
    summary: str
    weather: str
    sunset: str
    elevation: str


def _numbers(text: str) -> set[str]:
    return set(NUMBER.findall(text.translate(MINUS_SIGNS)))


def _allowed(facts) -> set[str]:
    return _numbers(" ".join(f"{label} {value}" for label, value in facts))


def _fallback(result: ToolResult) -> str:
    if not result.ok:
        return "I could not check this one. Look it up before you set off."
    if result.said:                      # its figures are listed under the recommendation anyway
        return result.said
    return ". ".join(f"{label}: {value}" for label, value in result.display) + "."


def compose(model, system: str, contents: list, question: str, results: dict[str, ToolResult], route_facts,
            timeout_s: float, street_facts=(), traffic: ToolResult | None = None):
    """Return (summary, recommendations, (prompt tokens, output tokens))."""
    # weather and hills come in plain words (their figures are shown under each recommendation); sunset keeps its times
    facts = {topic: ({"status": "ok", "facts": results[topic].words or dict(results[topic].scores)} if results[topic].ok
                     else {"status": "unavailable"}) for topic in TOPICS}
    if route_facts:      # so that "how long will it take?" can be answered with a number that passes the check
        facts["route"] = dict(route_facts)
    instruction = INSTRUCTION
    if traffic is not None:
        facts["traffic"] = {"status": "ok", "facts": dict(traffic.scores)} if traffic.ok else {"status": "unavailable"}
        instruction += TRAFFIC_INSTRUCTION if traffic.ok else NO_TRAFFIC_INSTRUCTION
    quoted = question.replace("<", "(").replace(">", ")")
    ask = types.Part(text=f"{instruction}\n<data>\nRider's question: {quoted}\nFacts: {json.dumps(facts, ensure_ascii=False)}\n</data>")
    turn = types.Content(role="user", parts=[*contents[-1].parts, ask])      # one user turn, after the tool results
    # a topic given in words may not quote any number (its figures are listed under it); the others only the facts' ones
    allowed = {topic: (_allowed(results[topic].scores + route_facts) if results[topic].ok and not results[topic].words
                       else set()) for topic in TOPICS}
    # street numbers belong in the summary only (the one-way warning), not in the weather, sunset or hill texts
    allowed["summary"] = (set().union(*allowed.values()) | _allowed(route_facts) | _allowed(list(street_facts))
                          | set().union(*(_allowed(results[t].scores) for t in TOPICS if results[t].ok)))
    if traffic is not None and traffic.ok:
        allowed["summary"] |= _allowed(traffic.scores)
    advice, wrong, tokens = None, {}, [0, 0]
    for _ in range(2):
        reply = model.generate(system, [*contents[:-1], turn], [], timeout_s, schema=Advice)
        tokens = [tokens[0] + reply.tokens[0], tokens[1] + reply.tokens[1]]
        try:
            advice = Advice.model_validate_json(reply.text)
        except ValidationError:
            advice, wrong = None, {"summary": ["not valid JSON"]}
        else:
            wrong = {name: sorted(_numbers(getattr(advice, name)) - allowed[name]) for name in allowed}
            wrong = {name: bad for name, bad in wrong.items() if bad or not getattr(advice, name).strip()}
        if not wrong:
            break
        log_event("advisor_advice_rejected", "Advice used a number the tools did not give", severity="WARNING",
                  fields=sorted(wrong))
        turn = types.Content(role="user", parts=[*turn.parts, types.Part(
            text=f"Your last JSON was rejected. Remove or correct these numbers: {json.dumps(wrong)}")])

    def text(name, default):
        return getattr(advice, name).strip() if advice and name not in wrong else default

    recommendations = []
    for topic in TOPICS:
        result = results[topic]
        item = {"topic": topic, "status": "ok" if result.ok else "unavailable", "text": text(topic, _fallback(result))}
        if result.ok:
            item["facts"] = [[str(k), str(v)] for k, v in result.display]
        recommendations.append(item)
    return text("summary", "Here is what I found for your ride."), recommendations, tuple(tokens)
