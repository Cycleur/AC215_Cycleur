# The road network: one for a state or the whole country, in tiles

Until stage 2 every region was an island. `regions/<region>/graph/` was read whole (Greater Boston: 1.3 million nodes),
no route could leave the region's box, and every request prepared the ride on the whole graph, three times over
(`/route/plan`, `/route/prescore`, `/route/stream`). Since stage 2 a region can be served by its state's road network:
one connected graph for the whole state, cut into tiles, of which a ride reads only the part it needs.

- The network of Massachusetts covers the whole state. Scores exist only where a region was cropped and scored (Greater
  Boston for now). Elsewhere routes are planned by distance and the cells are grey.
- The interface to the search algorithm did not change: `prepare(graph, …) → Prepared`, then `search(graph, prep, …)`
  ([search-interface.md](search-interface.md)). The graph is just smaller and made of tiles.
- Since 2026-12-06 every region must be listed by a network: the API reads only tiles (no region's own graph any more),
  and a region no network lists is not served (left out of `/regions`, 404 for a ride or a place search). The test region
  is served by `tests/data/networks/boston`. A region can be the whole state: region-builder's `prepare --network` crops
  every cell under the network's roads (Massachusetts: 626,582 cells, `state_ma`).

## Format

Everything is under `gs://<bucket>/networks/<network>/` (written by `src/routing-graph/tiles.py`):

| File | Contents |
|---|---|
| `network.json` | name, OSM files and dates, tile resolution, every tile with its node and edge counts, the regions it serves, the tiles with cells (`cell_tiles`) and per model with scores (`score_tiles`), and in networks built before 2026-12-28 `ref_lat` |
| `graph/<tile>/nodes.parquet` | `node` (network-wide number: OpenStreetMap's own since 2026-12-28), `lon`, `lat`, `signal` |
| `graph/<tile>/edges.parquet` | `edge` (network-wide number), `u`, `v`, `length_m`, `cells`, `coords` and the road attributes, as in a region's graph |
| `restrictions.parquet` | the whole network's turn restrictions (small): `from_way`, `via` (node), `to_way`, `kind` (`no` or `only`), `via_ways` (streets in between, as on a divided road), `hours` (when it holds, as OSM writes it), `tile` (the junction's, so a ride looks only at the rules near it) |
| `states/<state>/` | each state's roads as `network-state` left them, for `network-join`; the API does not read them |
| `cells/<tile>.parquet` | the cells with an aerial tile: the only ones the Model Service can score |
| `scores/<model_run_id>/<tile>.parquet` | precomputed scores, per tile and per model |

- Tiles are H3 cells of resolution 6 (about 36 km², 3.5 km across). Greater Boston is 74 tiles, with a median of 15,000
  nodes and at most 50,000. Resolution 5 would put up to 280,000 nodes in one tile, so even a short ride would read a
  million nodes.
- An edge is stored in the tile of its `u` node, and a tile's node table also holds the far ends of its edges. So any set
  of tiles joins into one graph by the node numbers.
- A cell (H3 resolution 10) belongs to the tile of its parent at resolution 6.
- Networks built before 2026-12-25 have no `via_ways`, `hours` or `walk` column, and still hold roads for buses alone and
  roads through closed gates. The API reads them too: it keeps to the restrictions at a single junction and knows no
  stretches to walk. `network-build` again to get the rest.
- Degrees are converted to metres at the latitude where the ride starts, rounded to a tenth, so a ride measures the same on
  any set of tiles. One latitude for the whole country would be 13% off in Texas and 20% at the Canadian border. Networks
  built before 2026-12-28 cover one state and name one latitude for all of it (`ref_lat`), which the API then uses.

## Building it

From `src/region-builder` ([README](../../src/region-builder/README.md#a-states-road-network-network-build-network-sync)):

```sh
python cli.py network-build --network us_ma                      # one state: network-state, then network-join
python cli.py network-state --network us --states rhode-island   # the country: every state on its own, on any machines
python cli.py network-join --network us                          # then all of them into one network
python cli.py network-sync --network us_ma --regions city_ma_greater_boston
```

A network can hold several states, and a ride then crosses from one into the next: the API only looks at tiles. Building
them all at once would take over a terabyte of memory, so it is done in two steps:

- `network-state` reads one state's OpenStreetMap file and stores its roads under `states/`. Junctions keep
  OpenStreetMap's own numbers, which are the same in the neighbours' files. Small islands stay for now, since a road through
  the next state may connect them. One process per CPU works on the roads.
- `network-join` puts the states together. Geofabrik's files hold every road that crosses a border whole, on both sides of
  it, so a tile that two states share gets the roads of both, each once. Only the largest connected part of the whole is
  kept. It works through files of a million edges, so it needs little memory.

The first two states joined this way, Massachusetts and New York along 20 km of their border, gave exactly the network that
one file of both gives: 49,732 nodes, 51,069 edges, 1,157 km.

- `network-build` reads the whole state's OpenStreetMap file (the same cached `massachusetts-latest.osm.pbf` the regions
  were built from), keeps the largest connected part and writes the tiles. Massachusetts, on a laptop: OSM read in 52 s,
  graph built in 4 minutes, 13 GB of memory at the peak. It has 6,130,964 nodes, 6,402,227 edges, 113,786 km of road, 691
  tiles and 374 MB. 277,392 OSM segments are outside the largest connected part: islands without a bridge (Nantucket,
  Martha's Vineyard) and private or cut-off bits.
- `network-sync` writes the cells and scores of the regions per tile and lists the regions in `network.json`. Greater
  Boston: 135,788 cells, 4 seconds. It holds one region at a time; a tile on a border waits for the other state's cells.
- `network-area` makes the whole network one area of the app: `regions/us/` with a box, an outline to about 2 km and the time
  zone of every part. The app plans a ride only between points of one area, so with an area per state no ride would leave
  its state. `network-sync --serves us` then lists that area in place of the states.
- The API must restart after `network-build`, `network-join` or `network-sync` (a new revision): it reads `network.json` and
  the score tiles once.

## How the API reads it (`api/network.py`)

`network.of_region(region_id)` gives the network whose `network.json` lists the region, else `None` (the region's own
graph). For a ride, `Network.area(start, end, max_detour, max_extra_m)` joins the tiles it needs:

1. The tiles on the straight line between the two points, and one ring of tiles around them.
2. Each point is snapped to its nearest node, and the shortest route on those tiles gives its length L. If the two points
   are not joined yet (the road goes around a bay), up to three more rings are added before `not_connected`.
3. Every tile touching the ellipse in which an allowed route can lie, and one ring around them. The ellipse holds the
   points whose straight distances to the two ends add up to at most (1 + detour) × L. A straight line is never longer
   than a road, so no allowed route leaves these tiles. Adding tiles can only shorten L and shrink the ellipse, so one
   step is enough.
4. The missing tiles are read (16 files at the same time) and joined, and `route_search.prepare` runs on that graph as
   before.

`NETWORKS_BUCKET` names the bucket of `networks/` when it is not the one with everything else (`GREENPATH_BUCKET`). An area made
by `network-area` is then read from there too. The Cloud Run deploy sets it (`src/deployment/cli.py`); docker compose takes it
from `.env`, and GKE does not set it: without it the API serves the single states in `GREENPATH_BUCKET`.

Kept in memory, least recently used first out:
- up to 400 graph tiles (`NETWORK_MAX_TILES`, about 4.5 MB each in memory);
- up to 4 joined graphs, and at most 3 million nodes in all (`NETWORK_MAX_NODES`, about 650 bytes a node; a ride across
  Greater Boston joins about a million);
- up to 400 tiles of cells and of scores;
- prepared rides for 15 minutes (16 at most, and their graphs within the same node budget), so `/plan`, `/prescore` and
  `/stream` of one ride prepare it once.

Nothing is read ahead. There is no default region: the API reads nothing at start-up, and a ride's tiles are read when its
two points are set, the same for every place. So the first ride in a place reads its tiles, and that has to be fast:
- Tiles, cells and scores are read 16 files at a time, with one storage client for the whole process.
- `network.json` lists the tiles that have cells (`cell_tiles`) and, per model, the tiles that have scores
  (`score_tiles`). `network-sync` writes both lists. The files of the other tiles are not looked for. With a
  `network.json` written before these lists existed, every tile is looked for.
- Each request's log says how many tiles it read and how long that took: `graph_tiles_read`, `graph_read_ms`,
  `cell_tiles_read`, `cell_read_ms`, `score_tiles_read`, `score_read_ms`.

Measured from a laptop, the first ride from Worcester to Back Bay (114 tiles, 59,745 cells), before and after:

| Step | Before | After |
|---|---|---|
| Reading and joining the graph | 184.8 s | 5.5 s |
| Finding which cells have imagery | 33.1 s | 0.4 s |
| Reading the scores | 33.9 s | 0.6 s |

The routes, cells and scores are the same.

After all the Greater Boston cases, Worcester included, the process used 3.3 GB. Cloud Run gives the API 8 GiB. The
Kubernetes deployment, with 4 GiB, sets 150 tiles and 1.5 million nodes.

Scores: in precomputed mode, the scores come from `scores/<model_run_id>/`. A cell without an aerial tile is not sent to
the Model Service: it has no score (neutral, grey). Without this, a ride that leaves Greater Boston would wake the GPU
service for cells it cannot score.

## The baseline

A cell's match (its colour, and what the search optimizes) is its scores standardized against a yardstick
(`route_search.cell_mismatch`). Since 2026-12-05 the yardstick is the same everywhere, for live and precomputed scores: the
model's own predictions on its training places (`api/yardstick.py`,
[baseline-experiment.md](baseline-experiment.md#decision-2026-12-05-the-models-own-yardstick)). It belongs to the model, not
to the network, so:

- nothing in a network has to be scored in advance for colours to work: live mode needs only the road network and the
  aerial imagery;
- the same street has the same colour in every ride and in both modes;
- each batch of live scores is coloured once, as it comes back.

Until 2026-12-28 `network-sync` still wrote a sample of 2,000 cells and each model's scores of it (`baselines/`), which nothing
read any more. The deploy checks the model's yardstick instead (`check_yardstick`).

## Errors

The three ways a ride can have no route each have a code in the 422 answer
([search-interface.md](search-interface.md#errors)):

```json
{"detail": "The start is 611 m from the nearest road we route on. Choose a spot closer to a road.",
 "code": "too_far_from_road", "which": "start", "distance_m": 611}
```

`not_connected` ("No road connects the start and the destination.") and `outside_coverage` ("The end is outside the area
we cover.", with `which`) are the other two.

## Checked on the regression cases

Each step was run on the Greater Boston regression cases and compared with the step before
([regression.md](regression.md#stage-2-locally)):

- Greater Boston's own graph cut into tiles gives exactly the routes of the whole graph, in all 25 routed cases (the
  tiles around a ride hold every road an allowed route can use).
- On the state network the 25 routes stay the same. Worcester to Back Bay is routed (62 km). Of three rides near the
  edge of the region's box, one finds a better route beyond the edge.
- The baseline sample changes some options in 6 of 29 cases, with the same fit on average, as the stage 1 experiment
  predicted.
- Both calls of a ride together take 0.91 s instead of 4.32 s (median, laptop).

The same checks run in the API tests on a small network cut from the Boston test region (`tests/test_network.py`,
`tests/data/networks/boston/`, resolution 7): for every case, the ride prepared on tiles must equal the ride prepared on
the whole graph (shortest route, allowed edges, cells); the invariants of the search hold on tiles; and the error codes,
caches, baseline and the filter on cells without an aerial tile are covered.

## Not done yet

- The frontend still lets riders pick points only inside the outlined regions, and shows `detail` as it is (stage 4).
- Aerial tiles and scores outside Greater Boston (region-builder, region by region).
- 83 % of the nodes have only two roads (points along a curve). Merging them would make the graph about five times
  smaller, but it changes how points are snapped, so it is left for the speed work of stage 4.
