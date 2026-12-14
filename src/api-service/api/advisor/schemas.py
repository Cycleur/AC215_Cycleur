"""Public saved-record IDs and the bounded internal context built by the API for the Advisor."""
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from api.routing import Coordinate, RoadConditions, RouteKind, Scenery as RouteScenery
from api.schemas import DimensionName

MAX_HISTORY = 12           # messages: 6 turns
MAX_HISTORY_CHARS = 4000   # per message
MAX_POINTS = 100           # points of the selected route
MAX_FULL_POINTS = 5000     # the same route in full, for tools that match it to roads
MAX_MEMORIES = 20          # habits kept for one rider

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Id = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


MemoryKind = Literal["speed", "temperature", "hills", "bike", "experience"]


class Memory(Strict):
    """A riding habit the rider asked the advisor to remember."""
    kind: MemoryKind
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    speed_kmh: float | None = Field(default=None, ge=5, le=45)      # kind "speed" only


class Client(Strict):
    now: AwareDatetime     # the rider's clock, with offset
    tz: str

    @field_validator("tz")
    @classmethod
    def known_time_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("unknown time zone") from error
        return value


class Turn(Strict):
    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_HISTORY_CHARS)]


class Weight(Strict):
    dimension: DimensionName
    weight: float = Field(ge=-1, le=1)


class Wish(Strict):
    text: str = Field(default="", max_length=2000)
    weights: list[Weight] = Field(default_factory=list, max_length=15)
    intensity: float = Field(default=0, ge=0, le=1)
    must_have: list[DimensionName] = Field(default_factory=list, max_length=15)


class Conditions(RoadConditions):
    model_config = ConfigDict(extra="forbid")


class Scenery(RouteScenery):
    model_config = ConfigDict(extra="forbid")
    stretches: list[tuple[float, float]] = Field(default=[], max_length=3)


class RouteSummary(Strict):
    kind: RouteKind
    distance_m: float = Field(ge=0)
    detour: float
    match: float = Field(ge=0, le=1)
    alternative: bool = False
    profile: dict[DimensionName, float] = Field(default_factory=dict, max_length=5)
    conditions: Conditions | None = None      # what OpenStreetMap records about the streets of this route
    scenery: dict[DimensionName, Scenery] = Field(default_factory=dict)   # the land along it, from satellite scores


class Route(Strict):
    state: Literal["chosen", "locked"]
    region_id: Id
    origin: Coordinate
    destination: Coordinate
    shortest_m: float = Field(ge=0)
    wish: Wish
    routes: list[RouteSummary] = Field(min_length=1, max_length=4)
    recommended: RouteKind
    selected: RouteKind
    selected_geometry: list[tuple[float, float]] = Field(min_length=2, max_length=MAX_POINTS)   # (lon, lat)
    full_geometry: list[tuple[float, float]] = Field(default_factory=list, max_length=MAX_FULL_POINTS)

    @field_validator("selected_geometry", "full_geometry")
    @classmethod
    def lon_lat_order(cls, points):
        if any(not (-180 <= lon <= 180 and -90 <= lat <= 90) for lon, lat in points):
            raise ValueError("points must be [lon, lat]")
        return points

    @model_validator(mode="after")
    def selected_is_listed(self):
        if self.selected not in {r.kind for r in self.routes}:
            raise ValueError("selected must be one of routes[].kind")
        return self

    @property
    def selected_summary(self) -> RouteSummary:
        return next(r for r in self.routes if r.kind == self.selected)


class ChatRequest(Strict):
    v: Literal[1]
    message: Message
    turn_id: Id
    ride_id: Id
    client: Client
    history: list[Turn] = Field(max_length=MAX_HISTORY)
    route: Route
    memories: list[Memory] = Field(default_factory=list, max_length=MAX_MEMORIES)


class StoredChatRequest(Strict):
    """Public contract; route context and earlier turns are loaded only by the API."""
    v: Literal[2]
    message: Message
    turn_id: Id
    ride_id: Id
    route_version_id: Id
    client: Client
