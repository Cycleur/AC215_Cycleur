"""The advisor's model client: the tuned model first, the base model when it fails or is slow (api/advisor/model.py)."""
import pytest

from api.advisor import model
from api.advisor.model import GeminiModel, Reply


@pytest.fixture
def calls(monkeypatch):
    """Record every model call instead of making it: [(model, location, timeout_s)]. A model in `failing` raises."""
    class Made(list):
        failing: set

    made, failing = Made(), set()

    def fake_call(self, name, location, system, contents, declarations, timeout_s, schema=None):
        made.append((name, location, timeout_s))
        if name in failing:
            raise TimeoutError("no answer")
        return Reply(text=f"from {name}")

    monkeypatch.setattr(GeminiModel, "_call", fake_call)
    monkeypatch.setattr(GeminiModel, "_tuned_off_until", 0.0)
    monkeypatch.setenv("GEMINI_MODEL", "base-model")
    monkeypatch.setenv("GEMINI_LOCATION", "global")
    monkeypatch.setenv("ADVISOR_MODEL", "tuned-endpoint")
    monkeypatch.setenv("ADVISOR_LOCATION", "us")
    made.failing = failing
    return made


def ask(timeout_s=60.0):
    return GeminiModel().generate("system", [], [], timeout_s).text


def test_the_tuned_model_answers_when_it_can(calls):
    assert ask() == "from tuned-endpoint"
    assert calls == [("tuned-endpoint", "us", model.TUNED_TIMEOUT_S)]


def test_without_a_tuned_model_the_base_model_answers(calls, monkeypatch):
    monkeypatch.delenv("ADVISOR_MODEL")
    assert ask() == "from base-model"
    assert [c[:2] for c in calls] == [("base-model", "global")]


def test_the_base_model_answers_when_the_tuned_one_fails(calls, capsys):
    calls.failing.add("tuned-endpoint")
    assert ask() == "from base-model"
    assert [c[:2] for c in calls] == [("tuned-endpoint", "us"), ("base-model", "global")]
    assert "advisor_model_fallback" in capsys.readouterr().out
    # the base model gets what is left of the time
    assert 59 < calls[1][2] <= 60


def test_a_failed_tuned_model_is_skipped_for_a_while(calls, monkeypatch):
    calls.failing.add("tuned-endpoint")
    clock = [1000.0]
    monkeypatch.setattr(model.time, "monotonic", lambda: clock[0])
    ask()
    calls.failing.clear()
    clock[0] += model.TUNED_PAUSE_S - 1
    assert ask() == "from base-model"            # still paused: not asked at all
    clock[0] += 2
    assert ask() == "from tuned-endpoint"        # asked again after the pause
    assert [c[0] for c in calls] == ["tuned-endpoint", "base-model", "base-model", "tuned-endpoint"]


def test_the_tuned_model_never_gets_more_time_than_the_turn_has_left(calls):
    ask(timeout_s=5.0)
    assert calls[0][2] == 5.0
