# Stage 1: what are "good" and "poor" measured against?

## The question

A cell's colour on the map, and the cost the search gives its roads, come from its 15 predicted scores turned into one number between 0 (poor) and 1 (good) for the rider's wish. `route_search.cell_mismatch` does this in three steps:

1. Standardize each dimension against a **baseline**: subtract the baseline's mean and divide by its standard deviation.
2. Add the standardized dimensions up with the wish's weights.
3. Stretch the result so that the baseline's 10th percentile is 0 and its 90th percentile is 1.

The baseline therefore decides what "good" means. Today it is **every cell of the region, scored in advance by the current model** (`regions.baseline`: 135,788 cells in Greater Boston, roads or not).

That causes three problems (issue 7):

- **Live scoring is not independent.** Live mode is meant to work with a new model before anything is precomputed. Its colours still come from the region's precomputed file for the *same* model. After a retrain, that file does not exist until the whole region is rescored. Until then the app silently falls back to the cells of the request: colours arrive only at the end, on another scale.
- **It does not scale to stage 2.** With one network per state, "the region" becomes the state. Every retrain would then need the whole state scored before colours work.
- **Colours change meaning between regions.** The same street would be "good" in one region and "middle" in another.

## The baselines compared

| Baseline | What it is | What it costs per model |
|---|---|---|
| `region` | Every scored cell of the region (today) | Score the whole region (135,788 cells in Greater Boston; a state is far more) |
| `request` | Only the cells of this request (today's fallback) | Nothing, but colours can only be sent once every cell is back |
| `sample_500`, `sample_2000` | 500 or 2,000 cells drawn at random from the region, fixed | Score that many cells once |
| `model_mix` | The model's own predictions on its training places: 21,274 cells from 25 places in 6 states | Nothing: every training run already writes `predictions*.parquet` |

## Method

`python -m regression.baseline_experiment` runs the 25 Greater Boston cases of the regression set, each with the app's default search area (Wide). For each baseline it compares two things against `region`:

- **Colours**, for each case with all five preferences:
  - the mean change of a cell's 0..1 match;
  - the share of cells that move to another third of the colour scale (poor, middle or good);
  - the rank correlation: are the same cells still the best ones?
- **Routes**, with the case's own preference:
  - whether the offered routes are the same;
  - how much of the recommended route runs on the `region` recommendation;
  - the *match loss*: the best option's match judged by the `region` yardstick, minus the best match `region` itself finds. This shows whether another baseline picks worse routes or only colours them differently.

For `request` it also measures how one cell's colour changes from request to request: the same street seen in two overlapping requests.

Model `dinov2_s-linear-seed42-ebcc811f`. Raw results: [`regression/snapshots/baseline-experiment.json`](../../src/api-service/regression/snapshots/baseline-experiment.json).

## Results

| Baseline | Cells | Mean colour change | Cells changing third | Rank correlation | Same 3 options | Recommended route on the `region` one | Mean longest detour | Best match (by `region`) |
|---|---|---|---|---|---|---|---|---|
| `region` | 135,788 | 0 | 0 % | 1.000 | 100 % | 100 % | +34 % | 0.499 |
| `sample_2000` | 2,000 | 0.004 | **1 %** | 0.996 | 60 % | **95 %** | +34 % | 0.500 |
| `sample_500` | 500 | 0.011 | 2 % | 0.981 | 48 % | 90 % | +33 % | 0.498 |
| `model_mix` | 21,274 | 0.104 | 21 % | 0.927 | 0 % | 55 % | +47 % | 0.510 |
| `request` | per request | 0.214 | **39 %** | 0.925 | 4 % | 52 % | +53 % | 0.528 |

"Same 3 options" is strict: all three routes must be identical, street for street. "Recommended route on the `region` one" is the share of the recommended route's length that runs on the route `region` recommends.

**`request` is not a usable definition of "good".**
- It moves 39 % of the cells to another third of the colour scale.
- The same street changes colour from one request to the next. A cell was seen with the same preference in two or more requests 92,875 times. Its match moved by 0.13 in the median, and in 38 % of these it changed third.
- It is worst for "quiet": 69 % of the cells change third.
- Measured against its own cells, every request has its "best 10 %" and "worst 10 %". The scale is stretched over a small area, so the search pulls harder. Routes become longer (+53 % against +34 %) for a slightly better match (0.528 against 0.499).
- So the colours and the trade-off depend on how far apart the two points are. They do not depend only on the streets.

**A small fixed sample is as good as the whole region.**
- 2,000 random cells give almost the same colours: 1 % of cells change third, rank correlation 0.996.
- The recommended route runs 95 % on the `region` one. In no case is the best option's match worse than with `region` by more than 0.008.
- 500 cells are already close (2 % of cells change third), but some cases differ more: in one case the best match differs by 0.027.
- So the baseline does not need the whole region scored: about 2,000 cells per model are enough. That is 68 times fewer than Greater Boston's 135,788.

**`model_mix` changes what "good" means rather than adding noise.**
- Measured against 25 places in six states, Boston's history and calm look different: 44 % of cells change third for "quiet" and 29 % for "historic", but only 5 % for "shade" and "water".
- Routes lean towards longer detours (+47 %).
- It costs nothing per model, but the change is a product decision, not a measurement fix.
- Only 4 % of its cells are in Massachusetts, all in towns and farmland of western Massachusetts.

## Decision (proposed)

1. **Measure "good" against a fixed sample of cells, scored by each model:** about 2,000 cells per area.
   - Store it per model, like `data/baselines/<model_run_id>/<area>.parquet` (2,000 × 15 numbers, under 250 KB).
   - The deploy step (`src/deployment/cli.py`) checks it the same way it checks the precomputed scores today.
   - Live mode then needs only these 2,000 cells scored by the new model, not the whole region.
   - Colours still stream batch by batch, because a cell's colour depends only on its own scores.
2. **The area is the state, from stage 2 on.** Draw the sample over the whole state's tiles, so the same street has the same colour in every tile and every request. This experiment only shows that 2,000 cells reproduce the region they come from. Whether 2,000 also cover a state's variety (city, suburbs, Berkshires) must be checked in stage 2 with state data. Use 5,000 if in doubt: still tiny.
3. **Drop `request` as a silent fallback.** If a model has no baseline yet, score the sample first, which takes seconds. Do not switch scales without telling the rider.
4. **Keep `model_mix` as a later option.** It is the only zero-cost baseline that is the same across states. Choose it only if "good compared to anywhere in the country" is what the app should show.

None of this changes code yet. `regions.baseline` stays as it is until stage 2 defines where tiles and baselines are stored.

**Later (2026-12-05, for a few hours): live scores used the ride's own cells** (`request` above), recoloured after each batch,
because no area sample can exist where nothing is scored in advance. Replaced the same day by the decision below.

## Decision (2026-12-05): the model's own yardstick

Live mode is the product in real use. The model keeps changing, so no place is scored in advance: only the road network
and the aerial imagery are prepared. Later the states and the region picker may go away too. So a live ride cannot be
measured against anything scored per area (`region`, `sample_<n>`). Precomputed mode is a demo of the same app once the
whole country can be rescored after each model; it should behave like live mode, only faster.

`model_mix` is the only yardstick that needs nothing scored in advance: every training run writes it. Both modes now use
it, with the stretch widened from the 10th..90th to the 2nd..98th percentile (`route_search.STRETCH`).

- `api/yardstick.py` reads `results/<training_id>/final/<model_run_id>/predictions.parquet` (and `predictions_train.parquet`
  when the run wrote it) once per process, for the model in `data/baselines/manifest.json`. For the current model that is
  21,274 cells.
- Each batch of live scores is coloured once, as it comes back: nothing waits for 300 cells, nothing is recoloured.
- The deploy (`src/deployment/cli.py`, `check_yardstick`) refuses a model without `predictions.parquet` holding the
  scores the Model Service returns.

### Tested again before the change

Same model, 28 regression cases × 5 preferences; `model_mix_wide` is `model_mix` with the 2..98 stretch.

| Baseline | Same street changes third between rides | Cells changing third vs `region` | Recommended route detour | Longest detour | Recommended route's match (by `region`) | Live mode can use it |
|---|---|---|---|---|---|---|
| `request` | 39 % | 37 % | +36 % | +50 % | 0.517 | yes |
| `region` | 0 % | 0 % | +33 % | +38 % | 0.500 | no |
| `model_mix` | 0 % | 20 % | +33 % | +45 % | 0.504 | yes |
| `model_mix_wide` | 0 % | 22 % | **+29 %** | **+37 %** | 0.493 | yes |

Only the validation predictions (2,876 cells, what newer training runs write) gave the same results as validation and
training together (21,274).

**The 10..90 stretch put too many cells at the top.** Measured against the training places, Greater Boston is greener
than most of them. With 10..90, 45 % of its cells had the best possible match for shade, 42 % for green and 27 % for
quiet, and the search could not tell them apart. With 2..98: 14 %, 8 % and 7 %.

**The model's country-wide verdicts match the street-view labels.** For 26 places in 6 states, the share of cells in the
good third, by the model's scores against `model_mix`, against the share by the street-view labels measured against the
labels of the same training cells:

| "Quiet": share of cells in the good third | The place's own cells | `model_mix` | Street-view labels |
|---|---|---|---|
| Downtown Boston (a test place, never seen in training) | 44 % | 5 % | 5 % |
| Seattle | 59 % | 7 % | 8 % |
| San Francisco | 36 % | 8 % | 8 % |
| Napa farmland | 63 % | 76 % | 78 % |
| Hadley farmland | 66 % | 74 % | 74 % |

Over all 26 places, `model_mix` is within 1 to 4 points of the labels on average for each of the five preferences. This
shows the model can tell places apart well enough for one country-wide scale. That "good" should mean good compared with
the whole country is the product decision.

**What it costs.**
- In dense downtowns most cells are poor for "quiet": 45 to 58 % of cells change third against `region` for that
  preference. The search still picks the quietest streets available there.
- The training places are 25 places in 6 states, only 4 % of their cells in Massachusetts. More suburbs and countryside
  in the training data would make the yardstick more representative.
- A new model brings a new yardstick, so colours can move slightly after a retrain.
- Any model the Model Service runs must ship `predictions.parquet` with the same 15 scores it returns. A model whose
  predictions have other columns (such as the 29 `street__` / `aerial__` outputs of the multitask runs) needs them turned
  into those 15 scores first, the same way the Model Service does.
