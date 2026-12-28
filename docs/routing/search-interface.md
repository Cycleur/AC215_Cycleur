# Route search: the interface between the data layer and the search algorithm

Two people change routing at the same time:

- **Data layer** (stage 2): where the road graph and the scores come from. Since stage 2 it is one connected network per state, stored in tiles that are loaded when needed ([network.md](network.md)).
- **Search algorithm** (stage 3): how the candidate routes are found and how three of them are chosen.

This page fixes the line between the two. Each side may rewrite everything on its own side of the line. Neither side changes the line itself without agreeing with the other. The rules that every search result must keep are tested: see `tests/test_route_invariants.py`.

## The two calls

```python
from api import route_search

prep = route_search.prepare(graph, start, end, max_detour=None, max_extra_m=None)        # data layer
result = route_search.search(graph, prep, X, weights, must_have, reference,
                             add_alternatives=True)                                      # search algorithm
```

`api/routing.py` calls them for every request: first `prepare`, then the scores of `prep.cells` (precomputed or live), then `search`.

### `prepare(graph, start, end, max_detour, max_extra_m) -> Prepared` (data layer)

`start` and `end` are `(lon, lat)`. `max_detour` and `max_extra_m` are the two caps the rider picks in the app (default `MAX_DETOUR` = 0.5 and `MAX_EXTRA_M` = 2000 m; the app sends 1.0 and 10 km); the smaller one wins (`detour_limit`).

| `Prepared` field | Meaning |
|---|---|
| `s`, `t` | Start and end nodes (the nearest nodes to the two points) |
| `snap_m` | How far each point is from its node, in metres |
| `base_nodes`, `base_edges`, `base_length` | The shortest route that keeps to one-way streets and turn restrictions; a metre where the bike must be walked counts like 4 (`road_graph.WALK_COST`) |
| `max_detour` | The detour that is actually allowed, as a fraction of `base_length` (after the km cap) |
| `allowed` | Edge ids inside the detour ellipse: every road that can lie on a route at most `(1 + max_detour) × base_length` long |
| `cells` | Indexes into `graph.cell_list` of the H3 cells under `allowed`, nearest to the shortest route first. **These are exactly the cells that get scored.** |

The data layer may change how the graph is stored, loaded and cut, and how the ellipse is computed (for example a smaller subgraph per request, or cached distances). It must keep these fields and their meanings.

### `search(graph, prep, X, weights, must_have, reference, add_alternatives) -> SearchResult` (search algorithm)

| Input | Meaning |
|---|---|
| `X` | Raw predicted scores, one row per `prep.cells`, 15 columns in `DIMENSION_NAMES` order. A NaN row means the cell has no score. |
| `weights` | 15 weights in −1..1 from the preference parser (0 = does not care) |
| `must_have` | Dimension indexes the rider insists on |
| `reference` | The yardstick the scores are standardized against. The app passes the model's own predictions on its training places (`api/yardstick.py`), for live and precomputed scores and every place. `None` means the scored cells of `X` itself (experiments only) ([baseline-experiment.md](baseline-experiment.md), [network.md](network.md#the-baseline)). |
| `add_alternatives` | The API always passes `True`: fill up to three options with routes that merely differ (an added route that fits better than the shortest one keeps the options in order, so there may be fewer than three) |

| `SearchResult` field | Meaning | Used by |
|---|---|---|
| `shortest` | The `Candidate` of `prep`'s shortest route | Shown dashed; the reference for `detour` |
| `options` | Up to three `Candidate`s named `efficient`, `balanced`, `preferred` | The route cards |
| `recommended` | `"shortest"` or one of the option names: the option the intensity asks for, among those worth their extra length (`_worth_it`); `"shortest"` when none is | The highlighted route |
| `intensity` | The largest absolute weight (how strongly the rider asked) | Picks `recommended` (≤ 0.4 efficient, ≤ 0.8 balanced, above preferred; the closest one worth its length) |
| `mismatch` | Per `prep.cells`: 0 = fits the wish, 1 = does not, NaN = no score | **The heat-map colours** (match = 1 − mismatch) |
| `candidates` | Every distinct route found, shortest first | The length/match trade-off chart |
| `improved` | At least one option fits the wish better than the shortest route | The "no better route" message |

A `Candidate` is `nodes`, `edges`, `length_m`, `match` (1 − the length-weighted mean mismatch of its roads) and `sensitivity` (free for the algorithm to use).

Where fewer than 20 % of the cells have a score (`routing.MIN_SCORED_SHARE`: a place not scored yet), the API does not call
`search` but `route_search.shortest_only` with the same inputs: the shortest route alone, measured the same way.

## What the search algorithm may change

Everything about **how** the routes are found:
- The cost of a road and the sensitivities.
- Sampling via-points, penalties, k-shortest paths.
- How three options are picked and spaced out.
- The shortest-path library.
- The speed.

## What it must keep

These rules are tested on every regression case with every preference, in `regression/invariants.py`:

1. `shortest` is `prep`'s shortest route.
2. Every route is one connected path from `prep.s` to `prep.t`, and its `length_m` is the sum of its edges. It makes no turn
   that is not allowed, and visits a node twice only to go round such a turn.
3. **No option is longer than `(1 + prep.max_detour) × prep.base_length`.** This was bug 1, fixed in `route_search.search`.
4. Options use only roads in `prep.allowed`. Cells outside the ellipse are never scored, so their colour is unknown.
5. At most three options, named from `OPTION_NAMES`. `preferred`, when there are two or more options, is the best match.
6. No two offered routes (the shortest one included) are the same. No two run along each other for `RELAXED_OVERLAP` (85 %) or more.
7. `match` is in 0..1. `mismatch` has one value per `prep.cells`, in 0..1 or NaN.
8. `recommended` is offered.
9. Among the options that fit better than the shortest route (by `MIN_GAIN`), a longer one fits better: no option is beaten by a shorter one on both length and match.
10. `recommended` is `"shortest"` or an option worth its extra length: sorted by length from the shortest route, each route kept fits better than the one kept before it by `MIN_GAIN_PER_DETOUR` (0.1) per unit of detour (+0.01 per +10 %), and at least by `MIN_GAIN`.

Two definitions also stay fixed until both sides agree on a change:
- How a cell's mismatch is computed (`cell_mismatch`, which uses `reference`). It sets the map colours as well as the search, and stage 1 is the decision about it.
- The names of the `timings_ms` fields (`prepare`, `parse_and_predict`, `search`, `response`). The logs and the regression comparisons read them.

## Errors

Implemented in stage 2. `prepare` (and the network's `area`) raise `NoRouteError` with a `code`; the API answers 422 with
`{"detail": <one sentence for people>, "code": ..., ...}`. `detail` is still a string, so clients that only show it keep
working. `/route/stream` prepares the ride before it starts streaming, so it gives the same 422.

| Situation | Answer |
|---|---|
| A point is more than `MAX_SNAP_M` (500 m) from any road | 422, `code` `too_far_from_road`, `which` (`start` or `end`) and `distance_m`: "The start is 611 m from the nearest road we route on. Choose a spot closer to a road." (Blue Hills) |
| The two points are not connected | 422, `code` `not_connected`: "No road connects the start and the destination." Possible on a state network (islands are not joined to the mainland) |
| A point is outside the network (more than a ring of tiles away from its roads) | 422, `code` `outside_coverage`, `which`: "The end is outside the area we cover." |
| Unknown region, or a region no network serves | `UnknownGraphError` → 404 |
| The bucket cannot be read | `RegionLoadError` → 503 |
| The Model Service fails or times out (live scores, or scoring a new model's baseline sample) | `error` event 502 / 504 in the stream |

`search` itself raises nothing for a normal request. With no preference it returns only the shortest route.

## Developing against it

The regression cases build the exact inputs of `search`, read the way the API reads them. No API, Gemini or Model Service is needed. From `src/api-service`:

```python
# REGIONS_ROOT=tests/data/regions  (the Boston test region, in git)
from api import route_search
from regression.cases import build, load_cases
from regression.invariants import violations

case = build(load_cases("city_ma_boston_big")[0])            # also: build(case, "water") for another preference
result = route_search.search(case.graph, case.prep, case.X, case.weights, case.must_have, case.reference,
                             add_alternatives=True)
assert violations(case.graph, case.prep, result) == []
```

Checks before every merge:

```bash
uv run pytest tests/test_route_invariants.py tests/test_route_search.py        # the rules, on the Boston test region
```

```bash
uv run python -m regression.run local --regions-root <regions folder> --region city_ma_greater_boston --out after.json
```

```bash
uv run python -m regression.run compare regression/snapshots/greater-boston-local.json after.json --regions-root <regions folder>
```

The production-size region (Greater Boston, about 100 MB) is not in git. See [regression.md](regression.md) for how to download it and how to measure the deployed app.
