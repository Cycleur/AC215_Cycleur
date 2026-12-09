"""Preference parser: turns the rider's description into weights over the 15 scenery dimensions with one Gemini call.
The description may come with a photo of a place, which Gemini reads into the same weights (the scores themselves still
come from aerial imagery alone).

Not the ride advisor (api/advisor/, the agent that answers questions about a chosen route). Here: the prompt, then a
harness around Gemini: ask, check, if it fails ask again with the error message, done once we get a valid Preference.
"""
import base64
import binascii
import re

from pydantic import ValidationError

from api import llm
from api.logging import log_event
from api.schemas import DIMENSIONS, AgentResult, Attempt, FollowUp, FollowUpResult, Preference, Triage, TriageResult

_dimension_lines = "\n".join(f"- {name}: {desc}" for name, desc in DIMENSIONS.items())

SYSTEM_INSTRUCTION = f"""
You turn a cyclist's description of the ride they want into preference weights over scenery dimensions.

Scenery dimensions (use these exact names, nothing else):
{_dimension_lines}

What a weight means:
Every dimension measures HOW MUCH of something is around the route (within about one city block), not whether it is good or bad;
only scenic_appeal is an overall judgement of attractiveness. A positive weight means the user wants more of it,
a negative weight means less. Weights go from -1.0 to 1.0.

Rules:
1. Direct wishes: 1.0 for what the user clearly wants, -1.0 for what they clearly want to avoid.
   Softer wording ("if possible", "a bit", "ideally", "最好", "有点") gets about 0.6; a passing mention about 0.3.
2. Wishes without their own dimension: use the closest dimensions as proxies and say "proxy" in the reason.
   These are starting points; adjust the weights to how strongly the user says it.
   - heavy traffic, busy or noisy roads, cars, safety from traffic -> road_width -1.0 (wide roads carry more and faster cars)
   - quiet, calm, peaceful -> road_width -0.6, commercial_district -0.3, urban_density -0.3
   - shade, cool, shelter from the sun -> tree_canopy 1.0, forest_environment 0.3
   - nature, green -> tree_canopy 0.6, grassland 0.5, forest_environment 0.4, water_access 0.3
   - crowds, busy streets -> commercial_district -0.5, urban_density -0.4
   - cafes, places to stop, lively streets -> commercial_district 0.8, urban_density 0.3
   - city feel, downtown -> urban_density 0.8, commercial_district 0.6, street_enclosure 0.4
   - countryside, rural -> farmland_pastoral 0.8, grassland 0.5, open_landscape 0.5, urban_density -0.6
   - views, open space, big sky -> open_landscape 1.0, street_enclosure -0.4
   - ugly, gritty, under highways -> industrial_area -0.6, visual_clutter -0.6
   Things no dimension measures (bike lanes, pavement quality, number of stops, distance, elevation gain): give them no weight;
   mention them in the reason of the nearest related weight, or leave them out.
3. Associations: also give smaller weights (0.2 to 0.5) to dimensions that usually come with what the user described,
   or that someone with this taste would likely enjoy or dislike. The closer the link, the bigger the weight.
   If a direct wish and an association disagree, the direct wish wins.
4. Similar dimensions: do not give two similar dimensions full weight unless the user asks for both.
   - trees or shade -> tree_canopy; woods or forest -> forest_environment (the other one gets an association weight)
   - lawns, parks, meadows -> grassland; fields, farms, orchards -> farmland_pastoral
   - open views -> open_landscape positive; city canyons -> street_enclosure positive (they usually move in opposite directions)
   - many buildings -> urban_density; tall buildings closing in -> street_enclosure
   - old buildings -> historic_character; unusual or colorful buildings -> architectural_character
5. scenic_appeal: 1.0 when the user asks for a beautiful or scenic ride; 0.3 as an association when the wish is about
   enjoying the surroundings; leave it out when the wish is purely practical (fast, direct, commute).
6. Leave out dimensions that have nothing to do with the description (they count as 0). Usually 2 to 7 dimensions.
   List each dimension at most once. Use one decimal place.
7. reason: a few words on why (direct wish, association, or proxy for what), in the user's language.
8. must_have: only dimensions the user says are required ("must", "only if", "has to", "一定要"), and only with a positive weight.
   Usually empty.
9. The user may write in any language. Always answer with the JSON format you are given.

A photo with the description:
The user may attach a photo of a place, with or without words. Read what it shows the way you read words.
P1. By default the user wants a ride past places like the one in the photo. Give 1.0 to the one to three dimensions that
    stand out most in it (0.6 when they show less clearly), and association weights (0.2 to 0.5) to what usually comes with
    them. A dimension the photo clearly lacks gets a negative weight only when that absence is part of its character
    (a forest path with no buildings at all: urban_density -0.5).
P2. When the words say the user does not want places like it ("avoid this", "not like this", "我不想去这种地方"),
    turn the signs over: what stands out in the photo gets negative weights.
P3. The words come first. They can add wishes, narrow the photo down ("just the trees") or contradict it; when the words
    and the photo disagree, the words win.
P4. Judge the scenery only. Light, weather, season, time of day, people, animals, vehicles and the camera angle are not
    dimensions: they get no weight. A street photo, a landscape and an aerial view all count.
P5. A photo that shows no outdoor place (a person, food, a screenshot of text): ignore it and use the words alone; with
    no words, answer with no weights.
P6. reason: say what in the photo it comes from ("photo: tall trees over the path"), in the language of the words,
    in English when there are none.
P7. must_have only from the words, never from the photo alone.

Examples:
"A shady ride along the river, avoid busy roads" ->
  tree_canopy 1.0, water_access 1.0, road_width -1.0, forest_environment 0.3, scenic_appeal 0.3
"想去有历史感的老街逛逛，顺便喝杯咖啡" ->
  historic_character 1.0, commercial_district 0.6, architectural_character 0.4
"Quiet countryside with open views, no city" ->
  farmland_pastoral 1.0, open_landscape 1.0, urban_density -1.0, grassland 0.5, road_width -0.6, street_enclosure -0.3
"""


# A photo with the description: a data URL of a JPEG, PNG or WebP image. The browser shrinks the picked file first (about
# 1024 px, JPEG), so a real photo is far below the limit.
IMAGE_MAX_CHARS = 2_000_000                         # about 1.5 MB of image
_DATA_URL = re.compile(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})\Z")
_MAGIC = {"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n", "webp": b"RIFF"}


def read_image(data_url: str) -> tuple[str, bytes]:
    """(mime type, bytes) of a data URL holding a JPEG, PNG or WebP image; ValueError for anything else."""
    match = _DATA_URL.fullmatch(data_url) if isinstance(data_url, str) and len(data_url) <= IMAGE_MAX_CHARS else None
    if not match:
        raise ValueError("Send a JPEG, PNG or WebP photo under 1.5 MB.")
    kind, payload = match.groups()
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("The photo could not be read.") from error
    if not raw.startswith(_MAGIC[kind]) or (kind == "webp" and raw[8:12] != b"WEBP"):
        raise ValueError("The photo is not the image type it says it is.")
    return f"image/{kind}", raw


def build_user_prompt(text: str, error: str | None = None, photo: bool = False) -> str:
    prompt = f"User description:\n{text}"
    if photo:
        # the description stays last before any error, where the offline substitute (fake_llm) looks for it
        prompt = ("The user attached the photo above: read it with the photo rules.\n\n"
                  + (prompt if text.strip() else "User description:\n(none, only the photo)"))
    if error:
        prompt += (
            "\n\nYour previous answer was rejected by the validator:\n"
            f"{error}\n"
            "Fix the problem and answer again."
        )
    return prompt


# Max number of times to ask
MAX_ATTEMPTS = 3


def _ask_until_valid(prompt_for, instruction: str, schema, photo, ask, event: str):
    """Ask, check with pydantic, and ask again with the validator's message, up to MAX_ATTEMPTS times.
    prompt_for(error) builds the user prompt. (value or None, attempts): None when every attempt failed."""
    attempts, error = [], None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        user_prompt = prompt_for(error)
        # Ask once. A failed call (network, quota and so on) also counts as a failed attempt
        try:
            raw = ask(user_prompt, instruction, schema) if photo is None else ask(user_prompt, instruction, schema, image=photo)
        except Exception as e:
            attempts.append(Attempt(prompt=user_prompt, raw="", error=f"LLM call failed: {e}"))
            log_event(f"{event}_call_failed", "Gemini call failed", severity="WARNING", attempt=attempt, error_type=type(e).__name__)
            continue
        # pydantic builds the object from the JSON and checks the schema's rules (known dimensions, each once, -1..1, a reason);
        # an invalid answer goes back to Gemini with the validator's message
        try:
            value = schema.model_validate_json(raw)
            attempts.append(Attempt(prompt=user_prompt, raw=raw))
            return value, attempts
        except ValidationError as e:
            error = str(e)
            attempts.append(Attempt(prompt=user_prompt, raw=raw, error=error))
            log_event(f"{event}_validation_failed", "Gemini response validation failed", severity="WARNING",
                      attempt=attempt, error_type=type(e).__name__)
    log_event(f"{event}_fallback", "Gemini attempts exhausted; using fallback", severity="WARNING")
    return None, attempts


# input is the user's text str, llm.ask gets the preference (json), output is a checked AgentResult (Preference + a record of every ask)
# If it is still invalid after MAX_ATTEMPTS asks, fall back to all 0
# ask can be swapped for a fake one, so tests don't call Gemini and cost nothing
# image: an optional photo (data URL, see read_image), sent with every ask
def get_preference(text: str, ask=llm.ask, image: str | None = None) -> AgentResult:
    photo = read_image(image) if image else None
    preference, attempts = _ask_until_valid(lambda error: build_user_prompt(text, error, photo=photo is not None),
                                            SYSTEM_INSTRUCTION, Preference, photo, ask, "preference")
    return AgentResult(preference=preference or Preference(), attempts=attempts, used_fallback=preference is None)


# ---------- A message after a route was chosen ----------

FOLLOWUP_INSTRUCTION = SYSTEM_INSTRUCTION + """
A follow-up message:
The rider already has routes planned for an earlier wish (given below with its weights) and has chosen one of them. Now they
wrote another message, maybe with a photo. Say what it is and answer in the follow-up format.
F1. intent: "refine" when the message asks to change the route: more or less of some scenery, other kinds of streets, shorter,
    longer, or a photo of places they want or do not want. "question" when it asks something about the route or the ride
    (weather, safety, time, what is along it, the sunset) or is small talk. When unsure, "question". For a question, leave
    every other field empty.
F2. weights: the whole new wish, not only the change. Start from the earlier weights and apply the message with rules 1-9 and
    the photo rules. By default the message adds to the earlier wish or changes it ("more water": raise water_access;
    "less city": lower urban_density), and earlier weights it does not touch stay as they were. Only when the message replaces
    something ("no more trees", "instead", "换成", "不要……了") drop or turn over the earlier weights it names; "only X now"
    replaces the whole wish. Keep the earlier reasons for weights that did not change.
    asked_for: the dimensions the message itself (its words or its photo) asks for more or less of, even when their weight
    stays the same (more water when water_access is 1.0 already).
F3. length: "shorter" when the message asks for a shorter or more direct route ("短一点"); "longer" when it allows a longer one
    ("a longer way is fine", "多绕也行", "don't mind the distance"); otherwise "same".
F4. unsupported: what the message asks for that neither a dimension (directly or as a rule 2 proxy) nor the length can do:
    slopes and hills, live traffic, traffic lights, bike lanes, pavement, street lights, a road or a place by its name, one
    part of the route only ("the second half": the whole route changes). One short phrase each, in the language of the
    message. Empty for a question; usually empty.
F5. must_have: keep the earlier must_have unless the message drops one; add one only when the message says it is required.
"""


def _earlier_lines(earlier_text: str, earlier: Preference) -> str:
    """The earlier wish, its weights and must_have, as the follow-up and triage prompts show them."""
    lines = "\n".join(f"- {w.dimension} {w.weight:+.1f} ({w.reason})" for w in earlier.weights) or "- (none)"
    return (f"Earlier wish:\n{earlier_text.strip() or '(a photo)'}\n"
            f"Earlier weights:\n{lines}\n"
            f"Earlier must_have: {', '.join(earlier.must_have) or '(none)'}\n"
            # the same weights as JSON, for the offline substitute (fake_llm)
            f"Earlier weights JSON: {earlier.model_dump_json()}\n\n")


def build_followup_prompt(text: str, earlier_text: str, earlier: Preference, error: str | None = None, photo: bool = False) -> str:
    prompt = _earlier_lines(earlier_text, earlier)
    if photo:
        prompt += "The rider attached the photo above with the new message: read it with the photo rules.\n\n"
    # the message stays last before any error, where the offline substitute looks for it
    prompt += f"New message:\nUser description:\n{text.strip() or '(none, only the photo)'}"
    if error:
        prompt += f"\n\nYour previous answer was rejected by the validator:\n{error}\nFix the problem and answer again."
    return prompt


def get_followup(text: str, earlier_text: str, earlier: Preference, ask=llm.ask, image: str | None = None) -> FollowUpResult:
    """What a message written after a route was chosen asks for: a question (for the advisor), or a change to the route
    with the whole new wish. If Gemini gives no valid answer it counts as a question, so the route never changes by mistake."""
    photo = read_image(image) if image else None
    followup, attempts = _ask_until_valid(
        lambda error: build_followup_prompt(text, earlier_text, earlier, error, photo=photo is not None),
        FOLLOWUP_INSTRUCTION, FollowUp, photo, ask, "followup")
    if followup is not None:
        followup = emphasize(followup, earlier)
    return FollowUpResult(followup=followup or FollowUp(intent="question"), attempts=attempts, used_fallback=followup is None)


EMPHASIS = 0.7      # "more water" when water_access is at 1.0 already: the other weights are brought this much closer to 0


def emphasize(followup: FollowUp | Triage, earlier: Preference) -> FollowUp | Triage:
    """A change that asks for more (or less) of dimensions whose weight is at the end of the scale already leaves the wish as
    it was; then the other weights shrink (x EMPHASIS), so those dimensions count for more. A change: a follow-up that refines
    the chosen route, or a wish typed before a route is ticked that builds on the routes on the map."""
    asked = set(followup.asked_for)
    same = {w.dimension: w.weight for w in followup.weights} == {w.dimension: w.weight for w in earlier.weights}
    change = followup.intent == "refine" if isinstance(followup, FollowUp) else followup.intent == "wish" and followup.builds_on
    if not change or not asked or not same or not any(abs(w.weight) >= 1 for w in followup.weights if w.dimension in asked):
        return followup
    weights = [w if w.dimension in asked else w.model_copy(update={"weight": round(w.weight * EMPHASIS, 1)}) for w in followup.weights]
    return followup.model_copy(update={"weights": weights})


# ---------- A message before a route is ticked ----------

TRIAGE_INSTRUCTION = SYSTEM_INSTRUCTION + """
A message before a route is ticked:
The rider has set the points of a ride on the map and wrote a message, maybe with a photo. Routes may already be planned for
an earlier wish (given below with its weights); the rider has not ticked one of them. Say what the message is and answer in
the triage format.
T1. intent: "question" when the message asks something about the ride or about cycling (weather, safety, rules, gear, the
    sunset, what is around) or is small talk. "wish" when it says what ride they want: scenery, kinds of streets, a shorter or
    longer way, or a photo of places they want or do not want. A wish may be worded as a question ("can you find a way by
    the river?"): that is a wish. When unsure, "wish". For a question, leave every other field empty.
T2. Without an earlier wish: builds_on is false, and the weights come from the message alone (rules 1-9 and the photo rules).
T3. With an earlier wish: builds_on is true when the message changes the routes planned for it rather than describing a
    ride of its own: more or less of something ("more water", "fewer cars"), a shorter or longer way, a comparison ("greener
    than these"), or one of the routes ("the second one", "this route", "这条"). Then the weights are the whole new wish:
    start from the earlier weights and apply the message; earlier weights it does not touch stay as they were, and only a
    message that replaces something ("instead", "no more trees", "换成") drops or turns over the earlier weights it names.
    builds_on is false when the message describes a whole ride on its own ("a quiet ride along the river"): then the weights
    come from the message alone and the earlier wish is dropped.
    asked_for: the dimensions the message itself (its words or its photo) asks for more or less of, even when their weight
    stays the same.
T4. length: "shorter" when the message asks for a shorter or more direct way ("短一点"); "longer" when it allows a longer one
    ("a longer way is fine", "多绕也行"); otherwise "same".
T5. unsupported: what the message asks for that neither a dimension (directly or as a rule 2 proxy) nor the length can do:
    slopes and hills, live traffic, traffic lights, bike lanes, pavement, street lights, a road or a place by its name. One
    short phrase each, in the language of the message. Usually empty.
T6. must_have: with builds_on, keep the earlier must_have unless the message drops one; otherwise rule 8 on the message alone.
T7. route_topic: for a question whose answer depends on the route actually ridden, what it asks about: "weather" (rain,
    wind, temperature or the forecast for the ride), "sunset" (the sunset, sunrise, the light or riding in the dark), "hills"
    (hills, climbs, slopes, elevation), "traffic" (traffic or busy roads on the way), "time" (how long the ride takes, when
    it ends). "none" for every other question (rules, safety, gear, technique, small talk) and for every wish.
"""


def build_triage_prompt(text: str, earlier_text: str, earlier: Preference, error: str | None = None, photo: bool = False) -> str:
    has_earlier = bool(earlier_text.strip() or earlier.weights)
    prompt = _earlier_lines(earlier_text, earlier) if has_earlier else "Earlier wish: none (no routes are planned yet)\n\n"
    if photo:
        prompt += "The rider attached the photo above with the message: read it with the photo rules.\n\n"
    # the message stays last before any error, where the offline substitute (fake_llm) looks for it
    prompt += f"Message:\nUser description:\n{text.strip() or '(none, only the photo)'}"
    if error:
        prompt += f"\n\nYour previous answer was rejected by the validator:\n{error}\nFix the problem and answer again."
    return prompt


def get_triage(text: str, earlier_text: str = "", earlier: Preference | None = None, ask=llm.ask,
               image: str | None = None) -> TriageResult:
    """What a message typed before a route is ticked is for: a question (for the advisor) or a wish for the ride, and with
    routes on the map already (earlier_text, earlier), whether the wish builds on them. If Gemini gives no valid answer it
    counts as a wish with no weights, as a description that could not be read does (get_preference)."""
    earlier = earlier or Preference()
    photo = read_image(image) if image else None
    triage, attempts = _ask_until_valid(
        lambda error: build_triage_prompt(text, earlier_text, earlier, error, photo=photo is not None),
        TRIAGE_INSTRUCTION, Triage, photo, ask, "triage")
    if triage is not None:
        if not (earlier_text.strip() or earlier.weights):
            triage = triage.model_copy(update={"builds_on": False})       # nothing on the map to build on
        triage = emphasize(triage, earlier)
    return TriageResult(triage=triage or Triage(intent="wish"), attempts=attempts, used_fallback=triage is None)
