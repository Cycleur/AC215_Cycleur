# Routing regression set

A fixed set of requests that every routing change is checked against: the detour-limit fix, the connected road network (stage 2), the baseline decision (stage 1) and the new search algorithm (stage 3). It answers two questions after each change: did the routes get better or worse, and did requests get faster or slower?

## The cases

[`src/api-service/regression/cases.json`](../../src/api-service/regression/cases.json) holds 38 cases:

- **11 in the Boston test region** (`city_ma_boston_big`, in git). These run in CI: `tests/test_route_invariants.py` runs each one with all five preferences.
- **27 in Greater Boston** (`city_ma_greater_boston`, the production region):
  - short, medium and long trips;
  - river crossings, coastline, parks and suburbs;
  - two cases that must fail with 422: a Blue Hills point 611 m from the nearest road, and a point in Worcester.

Every case sends the app's default search area, **Wide** (up to twice the shortest route, at most 10 km longer). Each case has one of five preferences (shade, water, quiet, historic, green):

- Sent to the deployed app, a case carries the preference as text, and Gemini parses it as usual.
- Run locally, it uses fixed weights instead, written the way the parser's rules turn that text into weights. Local runs therefore need neither Gemini nor the Model Service, and give the same result every time.

Add new cases at the end, and never change existing ones: snapshots are compared by case name.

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
uv run python -m regression.run local --regions-root ~/greenpath-regions --region city_ma_greater_boston --label "my change" --out after.json
```

```bash
uv run python -m regression.run compare regression/snapshots/greater-boston-local.json after.json --regions-root ~/greenpath-regions
```

The saved snapshots in [`src/api-service/regression/snapshots/`](../../src/api-service/regression/snapshots/):

| File | What it is |
|---|---|
| `greater-boston-local-main.json` | `main` before the detour fix, run locally |
| `greater-boston-local.json` | `Cycleur-V1` with the detour fix, run locally: **the reference for stage 2 and 3** |
| `greater-boston-prod-before.json` | The deployed app before any stage 2 change (to be measured, see below) |
| `baseline-experiment.json` | The stage 1 experiment's raw results ([baseline-experiment.md](baseline-experiment.md)) |

Local timings come from a laptop. Compare timings only between snapshots taken on the same machine; the deployed app is measured separately.

## Measuring the deployed app (once, before the next deploy)

Cloud Run's 2 vCPUs are several times slower than a laptop, so the "before" speed has to be measured on the deployed app itself. Measure it any time before the first stage 2 deploy: until then, the deployed app is still the old code.

1. Open the site in Chrome and sign in.
2. Open the developer console on the site (⌥⌘J) and run the following. It copies your Firebase ID token to the clipboard. Do not paste the token anywhere else; it expires after one hour.

   ```js
   const db = await new Promise(r => { const q = indexedDB.open('firebaseLocalStorageDb'); q.onsuccess = () => r(q.result); });
   const rows = await new Promise(r => { const q = db.transaction('firebaseLocalStorage').objectStore('firebaseLocalStorage').getAll(); q.onsuccess = () => r(q.result); });
   copy(rows.find(x => x.value?.stsTokenManager).value.stsTokenManager.accessToken);
   ```

3. In a terminal, from `src/api-service`, put the token in a variable (the script reads it from there and never prints it), then run the cases one at a time against the site:

   ```bash
   export GREENPATH_ID_TOKEN="$(pbpaste)"
   ```

   ```bash
   uv run python -m regression.run http --url https://<the site> --region city_ma_greater_boston --label "prod before" --out regression/snapshots/greater-boston-prod-before.json
   ```

   - It takes about 20–40 minutes: 27 cases at the speed users see.
   - The API runs a single instance, so run it when nobody else is using the app.
   - The file is saved after every case. If the token expires partway, sign in again, copy the token again, and run the same command with `--resume`: it keeps the cases already measured and runs only the rest.

4. Compare against a later deploy in the same way. For example, a preview deploy of stage 2:

   ```bash
   uv run python -m regression.run compare regression/snapshots/greater-boston-prod-before.json prod-after.json --regions-root ~/greenpath-regions
   ```
