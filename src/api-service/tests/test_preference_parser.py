# Unit tests for preference_parser.py (the harness around Gemini) and fake_llm.py: all use a fake LLM, so no Gemini calls, no key, no cost.
# The test ideas come from teammate Zhu's version of test_agent.py (bad input, retries, running out of attempts), changed to our format:
# our harness does not raise on failure, it falls back to all 0 instead (used_fallback=True).
import base64
import json

import pytest
from pydantic import ValidationError

from api import fake_llm, llm, preference_parser
from api.schemas import Preference


# Build a JSON reply Gemini might send: one dimension, one weight
def reply(dimension="water_access", weight=1.0, reason="test"):
    return json.dumps({"weights": [{"dimension": dimension, "reason": reason, "weight": weight}], "must_have": []})


# Fake LLM: returns prepared answers in order, and records every prompt it gets
class ScriptedLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, user_prompt, system_instruction, response_schema):
        self.prompts.append(user_prompt)
        return self.answers.pop(0)


# ---------- harness loop ----------
# Valid on the first try: only 1 ask, no fallback
def test_valid_first_try():
    fake = ScriptedLLM(reply("water_access", 1.0))
    result = preference_parser.get_preference("想看水", ask=fake)
    assert len(result.attempts) == 1 and not result.used_fallback
    assert result.preference.as_vector()["water_access"] == 1.0


# First try invalid: the second ask must carry the error in the prompt, then it passes
def test_retry_carries_error():
    fake = ScriptedLLM(reply("beach", 1.0), reply("water_access", 1.0))
    result = preference_parser.get_preference("想看海", ask=fake)
    assert len(result.attempts) == 2 and not result.used_fallback
    assert result.attempts[0].error is not None and result.attempts[1].error is None
    assert "rejected" in fake.prompts[1] and "rejected" not in fake.prompts[0]


# Invalid for all MAX_ATTEMPTS asks: stop and fall back to all 0 (no endless retries)
def test_fallback_after_max_attempts():
    fake = ScriptedLLM(*["not json"] * preference_parser.MAX_ATTEMPTS)
    result = preference_parser.get_preference("随便", ask=fake)
    assert len(result.attempts) == preference_parser.MAX_ATTEMPTS and result.used_fallback
    assert not any(result.preference.as_vector().values())


# The LLM call itself fails (no network, quota): counts as a failed attempt, ends in the fallback, so the whole request doesn't crash
def test_llm_exception_counts_as_failed_attempt():
    def broken(*args):
        raise RuntimeError("quota exceeded")
    result = preference_parser.get_preference("随便", ask=broken)
    assert result.used_fallback
    assert all("LLM call failed" in a.error for a in result.attempts)


# ---------- bad input gets stopped by pydantic ----------
@pytest.mark.parametrize("raw", [
    reply("water_access", 1.2),                # outside [-1, 1]
    reply("water_access", -1.2),
    reply("beach", 1.0),                       # not in the dimension list
    reply("water_access", float("nan")),       # NaN (json.dumps writes it as NaN)
    reply("water_access", float("inf")),       # infinity (written as Infinity)
    '{"weights": [{"dimension": "water_access", "weight": 1.0}]}',  # missing reason
    '{"weights": [{"dimension": "water_access", "reason": "a", "weight": 1}, '
    '{"dimension": "water_access", "reason": "b", "weight": -1}]}',  # same dimension twice
    "{bad json",                               # not valid JSON
])
def test_invalid_replies_rejected(raw):
    with pytest.raises(ValidationError):
        Preference.model_validate_json(raw)


# ---------- offline stand-in fake_llm ----------
# The stand-in's output must pass the same validation, and get positive/negative and soft/hard right
@pytest.mark.parametrize("text, expected", [
    ("想沿着河骑，最好有树荫，别有太多车", {"water_access": 1.0, "tree_canopy": 0.6, "road_width": -1.0}),
    ("Ride along the river, shade if possible, avoid traffic", {"water_access": 1.0, "tree_canopy": 0.6, "road_width": -1.0}),
    ("我想走自行车道", {}),   # there is no bike lane dimension, and "bike lane" must not be read as traffic either
])
def test_fake_llm_rules(text, expected):
    preference = Preference.model_validate_json(fake_llm.fake_ask(f"User description:\n{text}"))
    vector = preference.as_vector()
    assert {k: v for k, v in vector.items() if v} == expected


# Words like "must" put the dimension into must_have
def test_fake_llm_must_have():
    preference = Preference.model_validate_json(fake_llm.fake_ask("User description:\n一定要有水"))
    assert preference.must_have == ["water_access"]


# Switch: with LLM_PROVIDER=mock, llm.ask() uses the stand-in and doesn't create a Gemini client
def test_llm_switch_to_mock(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    raw = llm.ask("User description:\n想看水", "", Preference)
    assert Preference.model_validate_json(raw).as_vector()["water_access"] == 1.0
    assert llm._client is None


# ---------- a photo with the description ----------
JPEG = b"\xff\xd8\xff\xe0" + bytes(16)
PHOTO = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()


def test_read_image_checks_the_type_and_the_bytes():
    assert preference_parser.read_image(PHOTO) == ("image/jpeg", JPEG)
    webp = b"RIFF" + bytes(4) + b"WEBPVP8 "
    assert preference_parser.read_image("data:image/webp;base64," + base64.b64encode(webp).decode()) == ("image/webp", webp)
    for bad in ["data:image/gif;base64,R0lGODlh",                                         # a type we do not take
                "data:image/png;base64," + base64.b64encode(JPEG).decode(),                 # says PNG, is a JPEG
                "data:image/jpeg;base64,@@@@",                                               # not base64
                "data:image/jpeg;base64," + "A" * preference_parser.IMAGE_MAX_CHARS,         # too big
                "https://example.com/photo.jpg", None]:
        with pytest.raises(ValueError):
            preference_parser.read_image(bad)


# The photo goes with every ask (retries too); the prompt says so and keeps the words, or says there are none
def test_the_photo_goes_with_every_ask():
    calls = []

    def fake(user_prompt, system_instruction, response_schema, image=None):
        calls.append((user_prompt, image))
        return "not json" if len(calls) == 1 else reply("tree_canopy", 1.0, "photo: trees")
    result = preference_parser.get_preference("我不想去这种地方", ask=fake, image=PHOTO)
    assert not result.used_fallback and len(calls) == 2
    assert all(image == ("image/jpeg", JPEG) for _, image in calls)
    assert "photo" in calls[0][0] and calls[0][0].endswith("User description:\n我不想去这种地方") and "rejected" in calls[1][0]
    preference_parser.get_preference("", ask=fake, image=PHOTO)
    assert "(none, only the photo)" in calls[-1][0]
    assert "P2." in preference_parser.SYSTEM_INSTRUCTION           # the photo rules are part of the instruction


# Without a photo the ask is the same as before (fakes and Gemini get no image argument)
def test_without_a_photo_no_image_is_sent():
    fake = ScriptedLLM(reply("water_access", 1.0))
    preference_parser.get_preference("想看水", ask=fake)
    assert fake.prompts == ["User description:\n想看水"]


# The offline substitute reads only the words: a photo alone gives no weights, the words still count
def test_mock_llm_reads_the_words_next_to_a_photo(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    assert not any(preference_parser.get_preference("", image=PHOTO).preference.as_vector().values())
    assert preference_parser.get_preference("想看水", image=PHOTO).preference.as_vector()["water_access"] == 1.0


# ---------- A message after a route was chosen (get_followup) ----------

EARLIER = Preference.model_validate({"weights": [{"dimension": "tree_canopy", "reason": "shade", "weight": 1.0}], "must_have": []})


# Gemini sees the earlier wish with its weights, then the new message (and the photo, with every ask)
def test_the_followup_prompt_holds_the_earlier_wish_and_the_message():
    calls = []

    def fake(user_prompt, system_instruction, response_schema, image=None):
        calls.append((user_prompt, system_instruction, image))
        return json.dumps({"intent": "refine", "weights": [{"dimension": "tree_canopy", "reason": "shade", "weight": 1.0},
                                                           {"dimension": "water_access", "reason": "河", "weight": 1.0}],
                           "length": "longer", "unsupported": ["坡度"]}, ensure_ascii=False)
    result = preference_parser.get_followup("多走河边，坡度小一点，多绕也行", "shady ride", EARLIER, ask=fake, image=PHOTO)
    prompt, instruction, image = calls[0]
    assert "shady ride" in prompt and "tree_canopy +1.0 (shade)" in prompt and prompt.endswith("User description:\n多走河边，坡度小一点，多绕也行")
    assert image == ("image/jpeg", JPEG) and "F2." in instruction and "P2." in instruction
    followup = result.followup
    assert followup.intent == "refine" and followup.length == "longer" and followup.unsupported == ["坡度"]
    assert followup.preference().as_vector()["water_access"] == 1.0


# No valid answer: it counts as a question, so the route does not change by mistake
def test_a_followup_gemini_cannot_answer_is_a_question():
    result = preference_parser.get_followup("hmm", "shady ride", EARLIER, ask=lambda *a, **k: "not json")
    assert result.used_fallback and result.followup.intent == "question" and result.followup.weights == []


@pytest.mark.parametrize("text,intent,length", [
    ("Is there water along it?", "question", "same"),
    ("what time is sunset", "question", "same"),
    ("能不能多走河边？", "refine", "same"),
    ("短一点", "refine", "shorter"),
    ("多绕也行，多一点湖", "refine", "longer"),
])
def test_fake_llm_tells_questions_from_changes(monkeypatch, text, intent, length):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    followup = preference_parser.get_followup(text, "shady ride", EARLIER).followup
    assert (followup.intent, followup.length) == (intent, length)
    if intent == "refine":                                     # the earlier wish stays in the new one
        assert followup.preference().as_vector()["tree_canopy"] == 1.0


# More of what is at the top of the scale already: the others count for less, so the wish is not the same as before
def test_more_of_a_dimension_at_its_top_makes_it_count_more(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    earlier = Preference.model_validate({"weights": [{"dimension": "water_access", "reason": "lakes", "weight": 1.0},
                                                     {"dimension": "tree_canopy", "reason": "trees", "weight": 1.0}]})
    followup = preference_parser.get_followup("more water", "lakes and trees", earlier).followup
    assert followup.preference().as_vector()["water_access"] == 1.0 and followup.preference().as_vector()["tree_canopy"] == 0.7
