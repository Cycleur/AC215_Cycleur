"""Shared contracts: the 15 scenery dimensions, preferences, model predictions, and browser responses."""
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

# The online dimension contract (dimensions.json), used by Gemini, validation, and scoring
_SPEC = json.loads(Path(__file__).with_name("dimensions.json").read_text(encoding="utf-8"))
SCHEMA_VERSION = _SPEC["schema_version"]
SCORE_MIN, SCORE_MAX = _SPEC["score_range"]
DIMENSIONS = {name: spec["description"] for name, spec in _SPEC["dimensions"].items()}
DIMENSION_NAMES = list(DIMENSIONS)

DimensionName = Literal[tuple(DIMENSION_NAMES)]
PredictionStatus = Literal["ok", "not_downloaded", "no_naip_coverage", "mostly_black"]


class DimensionWeight(BaseModel):
    dimension: DimensionName
    reason: str = Field(description="Very short reason, in the user's language")
    weight: float = Field(ge=-1, le=1, description="1 = strongly wants, -1 = strongly avoids, in between = partial / associated")


class Preference(BaseModel):
    weights: list[DimensionWeight] = []
    must_have: list[DimensionName] = []

    @model_validator(mode="after")
    def no_duplicate_dimensions(self):
        names = [w.dimension for w in self.weights]
        if len(names) != len(set(names)):
            raise ValueError("each dimension may appear only once")
        return self

    def as_vector(self) -> dict[str, float]:
        # Dimensions Gemini did not mention have zero weight.
        vector = dict.fromkeys(DIMENSION_NAMES, 0.0)
        vector.update({w.dimension: w.weight for w in self.weights})
        return vector


class FollowUp(BaseModel):
    """A message written after a route was chosen: a question for the advisor, or a change to the route (preference_parser)."""
    intent: Literal["refine", "question"]
    weights: list[DimensionWeight] = []       # the whole new wish (the earlier one with the message applied); empty for a question
    must_have: list[DimensionName] = []
    length: Literal["same", "longer", "shorter"] = "same"
    asked_for: list[DimensionName] = Field(default=[], description="The dimensions the message itself asks for more or less of")
    unsupported: list[str] = Field(default=[], max_length=6,
                                   description="What the message asks for that no dimension can do, in the user's language")

    @model_validator(mode="after")
    def no_duplicate_dimensions(self):
        names = [w.dimension for w in self.weights]
        if len(names) != len(set(names)):
            raise ValueError("each dimension may appear only once")
        return self

    def preference(self) -> Preference:
        return Preference(weights=self.weights, must_have=self.must_have)


# What a question asked before a route is ticked needs a route for (the advisor's tools read the ticked route)
RouteTopic = Literal["none", "weather", "sunset", "hills", "traffic", "time"]


class Triage(BaseModel):
    """A message typed before a route is ticked (preference_parser.get_triage): a question for the advisor, or a wish for the
    ride. With routes on the map already (an earlier wish), builds_on says whether the wish changes those routes ("shorter",
    "more trees than these", "the second one") rather than describing a ride of its own."""
    intent: Literal["wish", "question"]
    builds_on: bool = False
    weights: list[DimensionWeight] = []       # the whole wish (with builds_on: the earlier one with the message applied)
    must_have: list[DimensionName] = []
    length: Literal["same", "longer", "shorter"] = "same"
    asked_for: list[DimensionName] = Field(default=[], description="The dimensions the message itself asks for more or less of")
    unsupported: list[str] = Field(default=[], max_length=6,
                                   description="What the message asks for that no dimension can do, in the user's language")
    # A question whose answer depends on the route ridden: the app keeps it and asks the advisor once a route is ticked
    route_topic: RouteTopic = Field(default="none", description="For a question: what about the route ridden it asks")

    @model_validator(mode="after")
    def no_duplicate_dimensions(self):
        names = [w.dimension for w in self.weights]
        if len(names) != len(set(names)):
            raise ValueError("each dimension may appear only once")
        return self

    def preference(self) -> Preference:
        return Preference(weights=self.weights, must_have=self.must_have)


class Wish(Preference):
    """A wish understood already (the understood event of POST /route/stream), sent back to plan it without reading the
    message again: its weights, must_have and length."""
    length: Literal["same", "longer", "shorter"] = "same"

    def preference(self) -> Preference:
        return Preference(weights=self.weights, must_have=self.must_have)


class Attempt(BaseModel):
    prompt: str
    raw: str
    error: str | None = None


class AgentResult(BaseModel):
    preference: Preference
    attempts: list[Attempt]
    used_fallback: bool


class FollowUpResult(BaseModel):
    followup: FollowUp
    attempts: list[Attempt]
    used_fallback: bool


class TriageResult(BaseModel):
    triage: Triage
    attempts: list[Attempt]
    used_fallback: bool


class Tile(BaseModel):
    h3_index: str


class TileScore(Tile):
    status: PredictionStatus = "ok"
    scores: dict[str, float] | None

    @model_validator(mode="after")
    def check_prediction(self):
        # Unavailable cells must have null scores; usable cells need exactly 15 finite scores in [0, 1].
        if self.status != "ok":
            if self.scores is not None:
                raise ValueError("Unavailable cells require scores=null")
        elif self.scores is None or set(self.scores) != set(DIMENSION_NAMES):
            raise ValueError("status=ok requires scores for exactly the 15 model dimensions")
        elif any(not SCORE_MIN <= value <= SCORE_MAX for value in self.scores.values()):
            raise ValueError(f"scores must be in [{SCORE_MIN}, {SCORE_MAX}]")
        return self
