"""The agent loop: ask the model, run the tools it asks for, give it the results, repeat until it answers.

The application is in charge: a fixed number of rounds, one time budget for the whole turn, a time limit per tool, and
every event the page sees is written here."""
import os
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextvars import copy_context

from google.genai import types

from api.advisor import briefing, context
from api.advisor.schemas import ChatRequest
from api.advisor.model import Call
from api.advisor.tools import Tool, ToolContext, ToolResult, ride
from api.logging import log_event

MAX_ROUNDS = 4          # model calls that may ask for tools; one more call after them has to answer
MAX_CALLS_PER_ROUND = 7     # one of each tool, and a second habit to remember
MAX_PROPOSALS = 3
TRAFFIC = "get_traffic"
TRAFFIC_AHEAD_MIN = 60   # a ride leaving later than this is not helped by the traffic right now


class AdvisorTimeout(RuntimeError):
    pass


class AdvisorError(RuntimeError):
    pass


def budget_s() -> float:
    return float(os.getenv("ADVISOR_BUDGET_S", "60"))


def _step(key, text, live=False, scores=None, note=""):
    event = {"type": "step", "key": key, "text": text[:160], "live": live}
    if scores:
        event["scores"] = [[str(k), str(v)] for k, v in scores]
    if note:
        event["note"] = note
    return event


def _run_tools(calls, tools: dict[str, Tool], ctx: ToolContext, emit) -> list[tuple]:
    """Run one round of tool calls at the same time. A tool that fails or is too slow becomes an error result."""
    started = []
    pool = ThreadPoolExecutor(max_workers=MAX_CALLS_PER_ROUND)
    try:
        for number, call in enumerate(calls):      # every call needs a response, or the next model call is rejected
            tool = tools.get(call.name)
            if tool is None or number >= MAX_CALLS_PER_ROUND:
                started.append((call, None, None))
                continue
            emit(_step(tool.key, tool.starting, live=True))
            started.append((call, tool, pool.submit(copy_context().run, tool.run, call.args, ctx)))
        done, begin = [], time.monotonic()
        for call, tool, future in started:
            if tool is None:
                code = "unknown_tool" if call.name not in tools else "too_many_calls"
                done.append((call, None, ToolResult.failed(code, "This call was not run", "Skipped a tool call")))
                continue
            limit = min(tool.timeout_s - (time.monotonic() - begin), ctx.deadline - time.monotonic())
            try:
                result = future.result(timeout=max(limit, 0))
            except FutureTimeout:
                log_event("advisor_tool_failed", "Advisor tool timed out", severity="WARNING",
                          tool=tool.name, error_type="Timeout")
                result = ToolResult.failed("timeout", "The source took too long", f"{tool.starting.rstrip('…')}: too slow.")
            except Exception as error:      # never show a tool's internals to the model or the rider
                log_event("advisor_tool_failed", "Advisor tool failed", severity="WARNING",
                          tool=tool.name, error_type=type(error).__name__)
                result = ToolResult.failed("failed", "The source is unavailable", f"{tool.starting.rstrip('…')}: failed.")
            emit(_step(tool.key, result.summary, scores=result.display, note=result.note))
            done.append((call, tool, result))
        return done
    finally:
        pool.shutdown(wait=False, cancel_futures=True)   # a stuck tool must not hold the answer back


def _collect(results, used: list, sources: list, topics: dict, traffic: list) -> None:
    """Remember what ran, the sources for the answer, each ride-advice topic's result and the traffic, if it was checked."""
    for call, tool, result in results:
        used.append({"tool": call.name, "ok": result.ok})
        sources.extend(s for s in result.sources if s not in sources)
        if tool and tool.topic:
            topics[tool.topic] = (call, result)
        elif tool and tool.name == TRAFFIC:
            traffic.append(result)


def _start_args(topics) -> dict:
    """The arguments (the start time) the model gave a ride-advice topic."""
    return next((dict(call.args) for call, _ in topics.values() if call.args), {})


def _soon(args: dict) -> bool:
    try:
        return int(args.get("start_in_minutes") or 0) <= TRAFFIC_AHEAD_MIN
    except (TypeError, ValueError):
        return True


def _complete_advice(by_name, topics, traffic, ctx, emit, used, sources):
    """Two of the three were asked for: the rider wants ride advice, so run the third as well (same start time), and check
    the traffic if they leave soon."""
    args = _start_args(topics)
    calls = [Call(t.name, args) for t in by_name.values() if t.topic and t.topic not in topics]
    if TRAFFIC in by_name and not traffic and _soon(args):
        calls.append(Call(TRAFFIC, {}))
    if calls:
        _collect(_run_tools(calls, by_name, ctx, emit), used, sources, topics, traffic)


def run(request: ChatRequest, model, tools: list[Tool], emit) -> dict:
    """Return the `answer` event. `emit` receives the `step` events as they happen."""
    started = time.monotonic()
    deadline = started + budget_s()
    ctx = ToolContext(request=request, deadline=deadline)
    by_name = {t.name: t for t in tools}
    system, contents = context.build(request)
    emit(_step("think", "Reading your question and your route…", live=True))
    used, sources, prompt_tokens, output_tokens, rounds = [], [], 0, 0, 0
    topics: dict[str, tuple] = {}
    traffic: list[ToolResult] = []
    proposals: list[dict] = []

    def finished(answer: dict) -> dict:
        if sources:
            answer["sources"] = sources
        if proposals:
            answer["memory"] = proposals[:MAX_PROPOSALS]
        if seen := next((r.overlay for r in reversed(traffic) if r.overlay), None):
            answer["traffic"] = seen
        return answer

    try:
        for rounds in range(1, MAX_ROUNDS + 2):
            left = deadline - time.monotonic()
            if left <= 0:
                raise AdvisorTimeout("The assistant took too long. Please try again.")
            declarations = [t.declaration for t in tools] if rounds <= MAX_ROUNDS else []
            try:
                reply = model.generate(system, contents, declarations, left)
            except Exception as error:
                if time.monotonic() >= deadline:
                    raise AdvisorTimeout("The assistant took too long. Please try again.") from error
                raise
            prompt_tokens += reply.tokens[0]
            output_tokens += reply.tokens[1]
            if rounds == 1:
                emit(_step("think", "Read your question and your route."))
            if not reply.calls:
                if not reply.text:
                    raise AdvisorError("No answer came back. Please try again.")
                return finished({"type": "answer", "text": reply.text})
            results = _run_tools(reply.calls, by_name, ctx, emit)
            contents.append(reply.content)
            contents.append(types.Content(role="user", parts=[
                types.Part(function_response=types.FunctionResponse(name=call.name, id=call.id, response=result.data))
                for call, _, result in results]))
            _collect(results, used, sources, topics, traffic)
            for _, _, result in results:
                if result.proposal and result.proposal not in proposals:
                    proposals.append(result.proposal)
            if len(topics) >= 2:
                # ride advice: always all three, worded by the model and checked by the application
                _complete_advice(by_name, topics, traffic, ctx, emit, used, sources)
                if set(topics) == set(briefing.TOPICS):
                    emit(_step("advice", "Putting the advice together…", live=True))
                    chosen = request.route.selected_summary
                    speed = ride.speed(ctx)      # the rider's own, when remembered: the same figure the tools used
                    route_facts = [["Route length", f"{chosen.distance_m / 1000:.1f} km"],
                                   ["Riding time", f"{round(chosen.distance_m / 1000 / speed * 60)} min at {speed:g} km/h"]]
                    try:
                        summary, recommendations, tokens = briefing.compose(
                            model, system, contents, request.message, {k: v[1] for k, v in topics.items()}, route_facts,
                            deadline - time.monotonic(), context.street_facts(chosen.conditions),
                            traffic=traffic[-1] if traffic else None)
                    except Exception as error:
                        if time.monotonic() >= deadline:
                            raise AdvisorTimeout("The assistant took too long. Please try again.") from error
                        raise
                    prompt_tokens, output_tokens = prompt_tokens + tokens[0], output_tokens + tokens[1]
                    emit(_step("advice", "Advice ready."))
                    return finished({"type": "answer", "text": summary, "recommendations": recommendations})
        raise AdvisorError("The assistant could not finish. Please try again.")
    finally:
        # metadata only: no question text, no answer, no coordinates
        log_event("advisor_turn", "Advisor turn finished", turn_id=request.turn_id, route_state=request.route.state,
                  history_messages=len(request.history), rounds=rounds, tools=used,
                  prompt_tokens=prompt_tokens, output_tokens=output_tokens,
                  latency_ms=round((time.monotonic() - started) * 1000))
