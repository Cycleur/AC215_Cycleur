# Routing regression set

A fixed set of requests that every routing change is checked against: the detour-limit fix, the connected road network (stage 2), the baseline decision (stage 1) and the new search algorithm (stage 3). It answers two questions after each change: did the routes get better or worse, and did requests get faster or slower?

## The cases

[`src/api-service/regression/cases.json`](../../src/api-service/regression/cases.json) holds 42 cases:

- **11 in the Boston test region** (`city_ma_boston_big`, in git). These run in CI: `tests/test_route_invariants.py` runs each one with all five preferences.
- **31 in Greater Boston** (`city_ma_greater_boston`, the production region):
  - short, medium and long trips;
  - river crossings, coastline, parks and suburbs;
  - three trips near the edge of the region's box (`burlington_lynnfield`, `sudbury_maynard`, `dedham_norwood`), whose search area reaches beyond it on the state network (stage 2);
  - Worcester to Back Bay (`outside_region`, 62 km): outside the region's box but inside the state. It failed with 422 until stage 2 and gives routes on the state network;
  - two cases that must fail with 422, with their `expect_code`: a Blue Hills point 611 m from the nearest road (`too_far_from_road`), and Concord, New Hampshire (`outside_coverage`).

Every case sends the app's default search area, **Wide** (up to twice the shortest route, at most 10 km longer). Each case has one of five preferences (shade, water, quiet, historic, green):

- Sent to the deployed app, a case carries the preference as text, and Gemini parses it as usual.
- Run locally, it uses fixed weights instead, written the way the parser's rules turn that text into weights. Local runs therefore need neither Gemini nor the Model Service, and give the same result every time.

Add new cases at the end, and never change existing ones: snapshots are compared by case name. The one exception so far is `outside_region`, which became routable with the state network (stage 2).

## Snapshots and comparisons

A run writes a snapshot: per case, the routes (length, detour, match and the geometry), the recommended route, and `timings_ms` (where the time went). It also records the wall time of `/route/plan` and of `/route/stream`, the two calls the app makes for each route. `compare` prints a Markdown table of what changed between two snapshots.

`compare` answers three questions:

1. **Did the routes change?** It checks each route's geometry, and whether any option goes over the detour limit.
2. **Did it get faster?** It compares `timings_ms` and the time of the whole request.
3. **Do the routes fit the preference better?** This part needs `--regions-root`.
   - Each run's own `match` was measured with that run's baseline and code. After a change to either, the numbers move even for the same street.
   - So `compare` measures every route of both runs again with one fixed yardstick ([`regression/yardstick.py`](../../src/api-service/regression/yardstick.py)): the cells under the route's geometry, scored against the current region baseline.
   - It then compares the best route **at equal detour**: at most +20 %, +50 % and +100 % longer than the shortest. A run that only finds better routes by riding further does not count as better.
   - The result reads like "within +50 %: mean Δ +0.04; better in 9, worse in 1 of 25".
   - The yardstick uses the model's predictions. Whether riders agree is a separate check (human ratings, or looking at the routes on the map).

From `src/api-service`, first download the production region once (about 100 MB; it stays out of git):

```bash
gcloud storage cp -r gs://ac215-notebook/regions/city_ma_greater_boston ~/greenpath-regions/
```

Then run the cases locally and compare against a saved snapshot:

```bash
uv run python -m regression.run local --regions-root ~/greenpath-regions --networks-root ~/greenpath-networks --region city_ma_greater_boston --label "my change" --out after.json
```

`--networks-root` routes Greater Boston on the state network, as the app does. Download it once too (374 MB):
`gcloud storage cp -r gs://ac215-notebook/networks/us_ma ~/greenpath-networks/`. It is needed: since 2026-12-06 a region is
routed only on a network (no region's own graph any more).

```bash
uv run python -m regression.run compare regression/snapshots/greater-boston-local.json after.json --regions-root ~/greenpath-regions
```

The saved snapshots in [`src/api-service/regression/snapshots/`](../../src/api-service/regression/snapshots/):

| File | What it is |
|---|---|
| `greater-boston-local-main.json` | `main` before the detour fix, run locally |
| `greater-boston-local.json` | `Cycleur-V1` with the detour fix, run locally: the reference before stage 2 |
| `greater-boston-local-stage2.json` | After stage 2 (state network, baseline sample), run locally: **the reference for stage 3** ([results below](#stage-2-locally)) |
| `greater-boston-prod-before.json` | The deployed app before any stage 2 change, measured on 5 December 2026 ([results below](#the-deployed-app-before-stage-2)) |
| `greater-boston-prod-after.json` | The deployed app after stage 2, measured on 5 December 2026 ([results below](#the-deployed-app-after-stage-2)) |
| `baseline-experiment.json` | The stage 1 experiment's raw results ([baseline-experiment.md](baseline-experiment.md)) |

Local timings come from a laptop. Compare timings only between snapshots taken on the same machine; the deployed app is measured separately.

## Measuring the deployed app (once, before the next deploy)

Cloud Run's 2 vCPUs are several times slower than a laptop, so the "before" speed has to be measured on the deployed app itself. Measure it any time before the first stage 2 deploy: until then, the deployed app is still the old code.

1. Open the site in Chrome and sign in.
2. Reload the page, so the site refreshes your sign-in token. Then open the developer console on the site (⌥⌘J; if Chrome refuses the paste, type `allow pasting` first) and run the following. It reads your Firebase ID token and says how many minutes it is still valid; if that number is not positive, reload the page and run it again.

   ```js
   indexedDB.open('firebaseLocalStorageDb').onsuccess = e => { e.target.result.transaction('firebaseLocalStorage').objectStore('firebaseLocalStorage').getAll().onsuccess = r => { window.t = r.target.result.find(x => x.value?.stsTokenManager).value.stsTokenManager; console.log('token valid for', Math.round((t.expirationTime - Date.now()) / 60000), 'min'); }; };
   ```

   Then copy the token to the clipboard with a second, separate line (Chrome's `copy` works only in a line typed into the console, not inside a callback). Do not paste the token anywhere else; it expires after one hour. Do not copy anything else before step 3 reads the clipboard, not even the commands of step 3: copying one replaces the token (the API then answers 401). Recall them with ↑ in the terminal instead, or paste them before copying the token. Do not paste the token into `read` either: a Mac terminal takes at most 1,024 characters on one line, and the token is longer.

   ```js
   copy(t.accessToken)
   ```

3. In a terminal, from `src/api-service`, put the token in a variable (the script reads it from there and never prints it), then run the cases one at a time against the site:

   ```bash
   export GREENPATH_ID_TOKEN="$(pbpaste)"
   ```

   ```bash
   uv run python -m regression.run http --url https://<the site> --region city_ma_greater_boston --label "prod before" --out regression/snapshots/greater-boston-prod-before.json
   ```

   - It takes about 6 minutes: 27 cases at the speed users see (about 14 s each).
   - The API runs a single instance, so run it when nobody else is using the app.
   - The file is saved after every case. If the token expires partway, sign in again, copy the token again, and run the same command with `--resume`: it keeps the cases already measured and runs only the rest.

4. Measure a later deploy in the same way, with another `--label` and `--out`, and compare the two:

   ```bash
   uv run python -m regression.run compare regression/snapshots/greater-boston-prod-before.json regression/snapshots/greater-boston-prod-after.json --regions-root ~/greenpath-regions
   ```

   `--regions-root` is the folder that holds `city_ma_greater_boston/`. If the fit table shows 0.500 everywhere, the
   scores were not found there.

## The deployed app before stage 2

Measured on 5 December 2026 with the steps above (`greater-boston-prod-before.json`). The deployed app was still `main`, without the detour fix.

**Outcomes.** All 27 cases behave as expected: 25 give routes, and the two that should fail (Blue Hills, 611 m from a road, and Worcester, outside the region) return 422.

**The detour bug is live.** In `coolidge_kenmore` the `preferred` option is 105 % longer than the shortest route, over the +100 % limit. The fix in `Cycleur-V1` is not deployed yet. The first deploy after it should show no option over the limit.

**Most routes differ from the local run, and that is expected.** 23 of the 25 routed cases have other routes than `greater-boston-local-main.json`, which runs the same code. The difference is the preference:

- The deployed app has Gemini read the case's text and turn it into weights. The local run uses the fixed weights in `cases.json`.
- `maverick_constitution_beach` shows it: the same three routes, but a best match of 0.177 locally and 0.067 deployed. Same streets, different weights.
- Measured with one fixed yardstick, the deployed routes fit as well as the local ones. Within +20 %, +50 % and +100 %, the mean Δ is −0.012, +0.001 and +0.010.

So compare local runs with local runs, and deployed runs with deployed runs, never one with the other. Gemini may also read the same text a little differently from one day to the next, so between two deployed runs, judge the routes by the fit table rather than by "changed".

**Where the time goes.** Medians over the 25 routed cases:

| | Local (laptop) | Deployed |
|---|---|---|
| `/route/plan`: the rider places the two points and sees the shortest route | 1.5 s | **4.7 s** |
| `/route/stream`: the rider describes the ride and gets the routes | 2.4 s | **8.9 s** |
| … of which `prepare` | 1.5 s | **4.6 s** |
| … of which `parse_and_predict` | 0.04 s (keyword parser) | 1.1 s (Gemini) |
| … of which `search` | 0.8 s | 2.7 s (up to 12.3 s) |
| Both calls together | 4.1 s | 14.0 s |

- **`/route/stream` computes `prepare` again.** `/route/plan` already did it for the same two points and limits when the rider placed them, and threw it away. Keeping it would cut the wait after a description from about 9 s to about 4.5 s. It is the largest single saving (stage 4).
- **Cloud Run is about 3 times slower than a laptop,** for `prepare` (3.1×) and `search` (3.4×) alike.
- **`search` grows with the number of cells.** The slowest case, `lexington_harvard`, scores 15,074 cells and searches for 12.3 s.
- **The Model Service played no part.** Every cell had a precomputed score, so no time went to live scoring.
- The first case's `/route/plan` took 9.7 s, probably a cold start of the instance.

## Stage 2, locally

Stage 2 ([network.md](network.md)) was checked in steps, each run locally on the same laptop and compared with the one
before. Medians over the 25 routed cases shared with the reference:

| | Before stage 2 (`greater-boston-local.json`) | Region graph, error codes, prepared once | Greater Boston in tiles | State network | State network and baseline sample (`greater-boston-local-stage2.json`) |
|---|---|---|---|---|---|
| Routes, compared with the column before | | all the same | all the same | all the same; Worcester routed; 1 edge case changed | 6 changed (other baseline) |
| `/route/plan` | 1.6 s | 0.21 s | 0.43 s | 0.56 s | 0.58 s |
| `/route/stream` | 2.56 s | 0.62 s | 0.38 s | 0.42 s | 0.40 s |
| … of which `prepare` | 1.57 s | 0 (kept from `/plan`) | 0 | 0 | 0 |
| … of which `search` | 0.88 s | 0.56 s | 0.34 s | 0.38 s | 0.37 s |
| Both calls together | 4.32 s | 0.88 s | 0.77 s | 0.92 s | 0.91 s |

- **Both calls are 4.3 times faster.** `/route/stream` no longer prepares the ride again, prepare itself is faster (cached
  length matrix, Dijkstra that stops at the reach of the ellipse), and searching a graph of a few tiles is faster than
  searching all of Greater Boston. The slowest case went from 6.7 s to 3.3 s.
- **Joining tiles costs `/route/plan` about 0.35 s.** The state network's tiles near the edge of Greater Boston are full,
  so rides there join more nodes than with Greater Boston's own tiles. Merging the nodes with only two roads (83 %) would
  make every graph about five times smaller (stage 4).
- **The routes stayed the same where they had to.** On the region graph and on Greater Boston in tiles, all 25 routes
  are identical to the run before. On the state network, only `burlington_lynnfield` changed: its search area reaches
  beyond the north edge of the box, where the region's graph had no roads, and it found a quieter route (best fit within
  +50 %: 0.28 → 0.43 by the fixed yardstick).
- **The baseline sample changed 6 of 29 routed cases, as the stage 1 experiment predicted.** By the fixed yardstick the
  fit is unchanged on average (mean Δ 0.000 within +20 %, +50 % and +100 %); the largest drop is −0.010
  (`charlestown_back_bay`).
- **Worcester to Back Bay (62 km) works but is slow:** `/route/plan` 3.0 s, search 12.3 s, 59,745 cells of which
  22,251 have no aerial tile (grey). Long rides are for the faster search of stages 3 and 4.
- **The errors carry their code:** `blue_hills_far_from_road` is `too_far_from_road` (612 m on the state network, 611 m on
  the region graph: another nearest road), `concord_nh_outside_state` is `outside_coverage`.
- No option of any case is over the detour limit.

## The deployed app after stage 2

Measured on 5 December 2026 on the deployed stage 2 (`09a2a1e`), with the same steps as before
(`greater-boston-prod-after.json`), and compared with `greater-boston-prod-before.json`. The instance was already warm.

**Outcomes.** All 31 cases behave as expected.
- The 25 cases routed before are still routed.
- Worcester to Back Bay (62 km) is now routed.
- Of the four new cases, three give routes, and `concord_nh_outside_state` answers `outside_coverage`.
- Blue Hills answers `too_far_from_road`.
- No option is over the detour limit. The `coolidge_kenmore` option at +105 % is gone (+44 % now), so the detour fix is live.

**Where the time goes.** Medians over the 25 cases routed in both runs:

| | Before stage 2 | After stage 2 |
|---|---|---|
| `/route/plan`: the rider places the two points and sees the shortest route | 4.7 s | **1.8 s** |
| `/route/stream`: the rider describes the ride and gets the routes | 8.9 s | **2.1 s** |
| … of which `prepare` | 4.6 s | 0 (kept from `/plan`) |
| … of which `parse_and_predict` | 1.1 s (Gemini) | 1.1 s (Gemini) |
| … of which `search` | 2.7 s (up to 12.3 s) | 0.9 s (up to 3.8 s) |
| Both calls together | 14.0 s (up to 23.9 s) | **3.6 s** (up to 9.8 s) |

- **The whole wait is about a quarter of what it was** (each case is 3.4 times faster at the median). After the
  description, the rider waits 2.1 s instead of 8.9 s, and half of that is Gemini reading the description.
- **Rides reaching beyond the tiles the instance holds are slow.** Tiles not yet in memory are read from the bucket
  during the request:
  - Worcester to Back Bay: `/route/plan` 25.7 s and `/route/stream` 36.2 s (`parse_and_predict` 11.2 s and search
    24.4 s), with 59,745 cells. Locally `/route/plan` took 3.0 s and search 12.3 s, so most of the extra time is probably
    reading road, cell and score tiles. It is not the Model Service: cells without an aerial tile are not sent.
  - `burlington_lynnfield`, just north of the box: 12.1 s for both calls together.

**Routes.** 7 of the 25 routed cases have other routes. By the fixed yardstick the fit is the same on average: the mean
Δ is +0.003, −0.001 and −0.008 within +20 %, +50 % and +100 %.

The one large drop is `medford_kendall` within +100 % (0.662 → 0.461). It comes from Gemini's weights, not from the code:
- Before, the deployed app found an option at +98 %.
- `greater-boston-local-main.json` runs the same code with the fixed weights of `cases.json` and finds nothing beyond
  +21 %; so do the detour fix and stage 2.
- After, the deployed app finds that same option at +17 %.

As noted above, judge two deployed runs by the fit table rather than by "changed".

## Live scores on the ride's own cells

**Superseded later on 5 December 2026:** both modes now measure against the model's own yardstick
([baseline-experiment.md](baseline-experiment.md#decision-2026-12-05-the-models-own-yardstick)). This section records what
the ride's own cells did while they were used.

Since `f9358bd`, live scores are measured against the cells of the ride itself instead of the area's fixed sample
([network.md](network.md#the-baseline)); precomputed scores keep the sample. Two local runs, on 5 December 2026, show what
the scale alone does to the routes: the same precomputed scores, with `routing.baseline` returning `None` (what live mode
does).

### The 31 cases

Compared with `greater-boston-local-stage2.json`:
- 28 of the 29 routed cases have other routes. No option is over the detour limit.
- **The options reach further.** The longest option's detour went from a median of +29 % to +47 % (mean +33 % → +51 %).
  These rides are short, so the +100 % cap is far away. On its own cells, a ride's small differences are stretched over
  the whole colour range, and the search pays more extra length for them.
- By the fixed yardstick: within +20 % mean Δ −0.017 (better in 5, worse in 11 of 29); within +50 % ±0.000; within
  +100 % +0.029 (better in 17, worse in 3).

### Long rides, 30 to 40 km in a straight line

The app is mostly used for rides of this length. 12 rides across Greater Boston (35 to 42 km by road), each with one of
the five preferences, ran on both scales with the share cap at +100 % and the distance cap at 3, 5, 10, 15 and 20 km
(the API allows at most 10 km; the experiment lifted that cap).

| Ride | Preference | Shortest | | Ride | Preference | Shortest |
|---|---|---|---|---|---|---|
| Bedford → Milton | green | 35.7 km | | Burlington → Braintree | green | 39.6 km |
| Reading → Westwood | shade | 40.6 km | | Winthrop → Sudbury | shade | 40.7 km |
| Lynn → Natick | quiet | 42.4 km | | Saugus → Norwood | quiet | 36.4 km |
| Revere → Framingham | water | 39.7 km | | Wakefield → Natick | water | 38.0 km |
| Quincy → Concord | historic | 40.9 km | | Lexington → Braintree | historic | 35.4 km |
| Stoneham → Framingham | green | 39.2 km | | Wayland → Quincy | shade | 36.5 km |

**The two scales.** The recommended route on the sample scale and on the ride's own cells, at the same limit:

| Distance cap | Overlap of the two recommended routes (median) | Rides under 50 % overlap | Best within +10 km, fixed yardstick (mean Δ) |
|---|---|---|---|
| 3 km | 91 % | 0 of 12 | −0.005 |
| 5 km | 77 % | 2 of 12 | +0.006 |
| 10 km | 75 % | 5 of 12 | +0.008 |
| 15 km | 59 % | 6 of 12 | −0.012 |
| 20 km | 55 % | 5 of 12 | +0.005 |

- At 10 km, 7 of the 12 rides keep nearly the same route and 5 take another way, equally good on average.
- **On long rides the live scale does not lengthen the options.** The distance cap binds first (+100 % of 40 km would be
  40 km), so both scales use the same room: at 10 km the options are a median 3.6 km longer than the shortest route on
  both.

**The distance cap.** The best route within each extra distance, by the fixed yardstick, mean over the 12 rides (sample
scale / ride's own cells):

| Distance cap | Within +2 km | Within +10 km | Any | Time, sample scale (median) | Cells (median / most) |
|---|---|---|---|---|---|
| 3 km | 0.506 / 0.504 | 0.513 / 0.507 | 0.513 / 0.507 | 6.7 s | 18,402 / 21,425 |
| 5 km | 0.500 / 0.505 | 0.527 / 0.533 | 0.527 / 0.533 | 8.6 s | 24,854 / 29,735 |
| **10 km** | 0.515 / 0.516 | **0.629 / 0.638** | 0.629 / 0.638 | 8.7 s | 38,408 / 44,588 |
| 15 km | 0.463 / 0.485 | 0.611 / 0.599 | 0.681 / 0.681 | 11.1 s | 51,830 / 59,313 |
| 20 km | 0.434 / 0.450 | 0.630 / 0.635 | 0.702 / 0.711 | 13.2 s | 65,624 / 74,161 |

**10 km is the best limit for rides of 30 to 40 km** (about +25 % of them):
- **5 → 10 km is the large step:** +0.10 within +10 km.
- **Beyond 10 km the farthest option improves a little** (+0.05 at 15 km, +0.07 at 20 km), **but the nearer options get
  worse.** Only three options are shown, so with more room they move further out: within +10 km 0.629 → 0.611 at
  15 km, within +2 km 0.515 → 0.463 at 15 km and 0.434 at 20 km.
- **It costs more:** 35 % and 70 % more cells, 30 % and 50 % more time at 15 and 20 km.
- **At 20 km live mode would fail.** The largest ride has 74,161 cells, more than the Model Service takes in one request
  (30 batches of 2,000). 15 km comes close, with 59,313.
- The share cap plays no part at this length.
- **Balanced (5 km) is tight for long rides:** its options are a median 1 km longer than the shortest route, and the best
  fit is 0.10 lower than at 10 km.

Not measured here:
- These runs used precomputed scores. How long the Model Service takes for the 38,000 cells of a long ride at 10 km (the
  median) is still to be measured on the deployed app.
- Times are from a laptop. The 10 km run on the sample scale ran alone, the others three at a time.
- The search alone takes 5 to 11 s per long ride, the largest share of the time.
