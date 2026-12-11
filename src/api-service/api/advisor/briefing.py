"""Ride advice: exactly three recommendations (weather, sunset, elevation). The numbers come from the tools, the model only
words them, and every number it writes is checked against the facts it was given. Current traffic, when it was checked,
is not a fourth recommendation: it goes into the summary."""
import json
import re

from google.genai import types
from pydantic import BaseModel, ValidationError, create_model

from api.advisor.tools import ToolResult
from api.logging import log_event

TOPICS = ("weather", "sunset", "elevation")
# A "-" counts as a minus sign unless it follows a digit, where it is a range ("6-7")
NUMBER = re.compile(r"(?:(?<![0-9])-)?\d+(?:[.:]\d+)?")
MINUS_SIGNS = str.maketrans({"\u2212": "-", "\uff0d": "-", ",": " "})

INSTRUCTION = """Now answer the rider with ride advice, as JSON.
- "summary": answer the question they actually asked, first. Asked whether to go or whether it suits them: a clear
  verdict ("Yes, a good time to go", "Yes, but wrap up warm", "Better wait"). Asked what to wear or prepare: name the
  items (a windproof jacket, gloves, a hat) and whether rain gear is needed, and keep to that (no traffic).
  Then the one or two reasons that matter most for this rider (cold, wind, rain, dark soon, hills), in plain words.
  Speak to what they said or what is remembered about them (for example that they feel the cold). At most one number:
  the time it gets dark, when that matters. If they ask about riding at night or in the dark, also say how much of the
  route is lit and how much is not mapped, from the street data, in words.
- "weather", "sunset", "elevation": one or two sentences each: what that fact means for this rider and what to do.
- Write every field in the same language as the rider's question quoted below (not the language of these instructions),
  in the same warm, plain voice as your other answers, without emoji.
- Use only numbers written in the facts below, copied exactly (times stay in 24-hour form). Do not convert or compute.
- Plain text only: no [words](# "...") notes; where the tool results have one, use only its words. The figures are
  shown under each recommendation, so say them in words ("cold", "a light breeze", "almost flat") and write as numbers
  only the times of sunset and dark.
- Keep the minus sign of a temperature below zero (write -3 °C, not "3 degrees below zero").
- If a topic is "unavailable", say that you could not check it, without any number."""


TRAFFIC_INSTRUCTION = """
- "traffic" in the facts is the motor traffic right now on the streets beside the route. Unless the rider only asked
  what to wear or prepare, add one sentence about it to the summary: slow stretches, closures or reports, that it is
  the traffic now, and, if the data covers only part of the route,
  that there is no data for the rest, in a natural phrase that fits its share ("no data for a small part of the route",
  "no data for about half of it"), not as a percentage. Never call the route clear, quiet or safe because of it."""
NO_TRAFFIC_INSTRUCTION = """
- "traffic" is "unavailable": say in one short sentence of the summary that live traffic could not be checked."""
# Two sentences the answer must carry, asked for as fields of their own so that no wording of the summary can drop them;
# the application puts them after the summary (in the rider's language: the model writes them)
ONE_WAY_INSTRUCTION = """
- "one_way": one sentence that warns the rider that part of the route goes against one-way streets: they must find a
  legal way there or walk the bike. It is shown right after the summary, so the summary itself leaves it out."""
REMEMBER_INSTRUCTION = """
- "remember": one short sentence saying they can tap Remember below to keep it (keep that English word). It is shown
  last, so the summary itself leaves it out."""
ONE_WAY_FALLBACK = "Part of this route goes against one-way streets: find a legal way there or walk your bike."
REMEMBER_FALLBACK = "You can tap Remember below to keep it."
# a summary that already says it (despite being told to leave it out) does not get it a second time
ALREADY_SAID = {"one_way": re.compile(r"one[- ]way|单行|逆行", re.I), "remember": re.compile(r"\bRemember\b")}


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


def _against_one_way(street_facts) -> bool:
    """Whether the street data says part of the route goes against one-way streets ("15 m of the route goes ...")."""
    return any(label == "One-way streets" and str(value)[:1].isdigit() for label, value in street_facts)


def compose(model, system: str, contents: list, question: str, results: dict[str, ToolResult], route_facts,
            timeout_s: float, street_facts=(), traffic: ToolResult | None = None, remember: bool = False):
    """Return (summary, recommendations, (prompt tokens, output tokens)). `remember`: a Remember button is waiting."""
    # weather and hills come in plain words (their figures are shown under each recommendation); sunset keeps its times
    facts = {topic: ({"status": "ok", "facts": results[topic].words or dict(results[topic].scores)} if results[topic].ok
                     else {"status": "unavailable"}) for topic in TOPICS}
    if route_facts:      # so that "how long will it take?" can be answered with a number that passes the check
        facts["route"] = dict(route_facts)
    instruction = INSTRUCTION
    if traffic is not None:
        facts["traffic"] = {"status": "ok", "facts": dict(traffic.scores)} if traffic.ok else {"status": "unavailable"}
        instruction += TRAFFIC_INSTRUCTION if traffic.ok else NO_TRAFFIC_INSTRUCTION
    must = {}                                    # field -> fallback, for the sentences that may not be left out
    if _against_one_way(street_facts):
        instruction += ONE_WAY_INSTRUCTION
        must["one_way"] = ONE_WAY_FALLBACK
    if remember:
        instruction += REMEMBER_INSTRUCTION
        must["remember"] = REMEMBER_FALLBACK
    schema = create_model("RideAdvice", __base__=Advice, **{name: (str, ...) for name in must}) if must else Advice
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
    if "one_way" in must:
        allowed["one_way"] = _allowed(list(street_facts))
    if "remember" in must:
        allowed["remember"] = set()
    advice, wrong, tokens = None, {}, [0, 0]
    for _ in range(2):
        reply = model.generate(system, [*contents[:-1], turn], [], timeout_s, schema=schema)
        tokens = [tokens[0] + reply.tokens[0], tokens[1] + reply.tokens[1]]
        try:
            advice = schema.model_validate_json(reply.text)
        except ValidationError as error:     # not JSON, or a field missing (a required sentence left out)
            advice, wrong = None, {str(e["loc"][0]) if e["loc"] else "summary": [e["msg"]] for e in error.errors()}
        else:
            wrong = {name: sorted(_numbers(getattr(advice, name)) - allowed[name]) for name in allowed}
            wrong = {name: bad for name, bad in wrong.items() if bad or not getattr(advice, name).strip()}
        if not wrong:
            break
        log_event("advisor_advice_rejected", "Advice used a number the tools did not give", severity="WARNING",
                  fields=sorted(wrong))
        turn = types.Content(role="user", parts=[*turn.parts, types.Part(
            text=f"Your last JSON was rejected. Fix these fields (numbers not in the facts, or missing): {json.dumps(wrong)}")])

    def text(name, default):
        return getattr(advice, name).strip() if advice and name not in wrong else default

    recommendations = []
    for topic in TOPICS:
        result = results[topic]
        item = {"topic": topic, "status": "ok" if result.ok else "unavailable", "text": text(topic, _fallback(result))}
        if result.ok:
            item["facts"] = [[str(k), str(v)] for k, v in result.display]
        recommendations.append(item)
    summary = text("summary", "Here is what I found for your ride.")
    summary = " ".join([summary, *(text(name, fallback) for name, fallback in must.items()
                                   if not ALREADY_SAID[name].search(summary))])
    return summary, recommendations, tuple(tokens)
