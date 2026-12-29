# region-builder

Prepares one area for the app from a box of coordinates (draw it in `tools/area-explorer/area_explorer.html`,
"Serving region" mode, which prints the command). Three steps, which can run one after the other or separately:

| Step | What it does | Writes |
|---|---|---|
| `prepare` | The road graph from OpenStreetMap; then the plan: every cell in the box and under its roads, grouped in chunks (H3 resolution 6, up to 2,401 cells each) | `graph/`, `plan.parquet`, `region.json` |
| `crop` | An aerial tile per cell, chunk by chunk, with data-collector's code and the training settings, into the shared cache. Each finished chunk is saved at once | `chunks/<chunk>.parquet` |
| `finish` | Joins the chunks (each cell exactly once), completes `region.json`, then scores every cell with the Model Service | `cells.parquet`, `scores/<model_run_id>.parquet` |

```sh
cd src/region-builder && sh docker-shell.sh                    # Docker Desktop running, gcloud login, .env at the repo root
python cli.py all --region city_ma_cambridge --bbox -71.16 42.35 -71.06 42.40    # the three steps
python cli.py crop --region city_ma_cambridge                   # after an interruption: only the missing chunks
python cli.py finish --region city_ma_cambridge
python cli.py score --region city_ma_cambridge                  # again after a new model
```

`--bbox` is `WEST SOUTH EAST NORTH` in degrees; 0.004° is added on every side. Up to 250,000 cells per region (a whole
state's roads instead of a box: `--network`, below).
For a long run keep the Mac awake: `caffeinate -i sh docker-shell.sh cli.py all --region ... --bbox ...`.
Up to about 30,000 cells a laptop is fine (about 10 tiles a second); larger regions go to Cloud Run.

## On Cloud Run (large regions)

The same steps run as two Cloud Run jobs in us-central1, started from your Mac by `cloud-run.sh`:

| Job | Runs | Size |
|---|---|---|
| `greenpath-region-builder` | `prepare`, `finish`, `score` | 1 task, 4 vCPU, 16 GiB (a whole state's roads), up to 2 h |
| `greenpath-region-crop` | `crop` | up to 16 tasks at once (one per chunk at most), 2 vCPU and 4 GiB each, up to 6 h; a failed task is retried twice |

Each crop task takes every n-th chunk (`CLOUD_RUN_TASK_INDEX` / `CLOUD_RUN_TASK_COUNT`), so tasks never share a chunk, and a
retried or rerun task skips the chunks already saved.

First time only (once per project), create the jobs' service account, let it read and write the bucket and call the
Model Service:

```sh
PROJECT=<GOOGLE_CLOUD_PROJECT from .env>
SA=greenpath-region-builder@$PROJECT.iam.gserviceaccount.com
gcloud iam service-accounts create greenpath-region-builder --project $PROJECT --display-name "GreenPath region builder"
gcloud storage buckets add-iam-policy-binding gs://ac215-notebook --member serviceAccount:$SA --role roles/storage.objectUser
gcloud run services add-iam-policy-binding greenpath-model-service --project $PROJECT --region us-east4 --member serviceAccount:$SA --role roles/run.invoker
```

Then, from `src/region-builder` on the Mac:

```sh
sh docker-build-push.sh                                              # the image, built in Cloud Build (again after code changes)
sh cloud-run.sh setup                                                # create or update the jobs (again after a new image)
sh cloud-run.sh all city_ri_providence -71.47 41.77 -71.36 41.86 16  # prepare, crop on 16 tasks, finish (and score)
sh cloud-run.sh crop city_ri_providence                              # after a failure: only the missing chunks; then finish
```

Each step waits for its job and prints a link to its logs (Cloud Console, Cloud Run, Jobs). Every crop task logs each chunk
with its speed. To stop a run: `gcloud run jobs executions list --region us-central1`, then
`gcloud run jobs executions cancel <execution> --region us-central1`; `crop` again picks up where it stopped.

## WebP copies of the tiles (`webp`)

In a Live ride the Model Service downloads the tile of every cell, and the download is what limits it (about 60 MB/s per
instance). A WebP at quality 95 is about a quarter of the PNG (Greater Boston: 18 GB of PNG, about 4.3 GB of WebP), with
the same 256 x 256 pixels. It is lossy: on Greater Boston the scores moved about a tenth of the model's own error.

`webp` ([`webp.py`](webp.py)) writes the WebP of every usable tile of a region into a tree beside the PNG tiles, which stay
(they are the way back: another quality, another format):

```
cache/naip_tiles/154m_256px/<naip item>/<h3>.png  ->  cache/naip_tiles_webp95/154m_256px/<naip item>/<h3>.webp
```

Only the missing ones are made, so it can be run again at any time. A run over the whole region (one task) then writes their
paths into `cells.parquet`, column `tile_path_webp` (empty where a tile has none, e.g. a damaged PNG: there the PNG is
used). `finish` writes `cells.parquet` anew without the column: run `webp` again after it.

```sh
python cli.py webp --region city_ma_cambridge                  # locally (the Mac: about 25 MB/s down, 1,000 tiles/s to convert)
sh cloud-run.sh webp city_ma_greater_boston 10                  # on Cloud Run: 10 crop-job tasks, then one task lists them
```

On Cloud Run each task takes one block of the region's sorted tiles (`CLOUD_RUN_TASK_INDEX` / `CLOUD_RUN_TASK_COUNT`).
After a code change: `sh docker-build-push.sh`, then `sh cloud-run.sh setup`. The Model Service downloads the WebP when
its `IMAGE_FORMAT` is `webp` (see src/model-service/README.md); it reads `cells.parquet` when it starts.

Training reads WebPs too (src/model-training, `--image-format webp`, the default), so the model learns on the images it
scores. `--training-id` converts the tiles of a training table (`training/<id>/dataset.parquet`, every split) instead
of a region; nothing else is written, the trainer finds each WebP by the same path rule. Run it before the first training
on that table: a missing WebP stops the training. `full_v2` has 25,380 tiles, about 3.4 GB of PNG.

```sh
sh cloud-run.sh webp-training full_v2 10                        # 10 crop-job tasks; again after a failure, only the missing ones
```

## A state's road network (`network-build`, `network-sync`)

The API routes a region on its state's road network when the network lists the region: one connected graph for the whole
state, cut into tiles that the API reads as a ride needs them ([docs/routing/network.md](../../docs/routing/network.md)).
Both commands write to `gs://<bucket>/networks/<network>/`, or to `--out` (a local folder or another gs:// path).

```sh
python cli.py network-build --network us_ma                                  # the state's roads (about 5 minutes)
python cli.py network-sync --network us_ma --regions city_ma_greater_boston  # cells, scores and baseline of these regions
python cli.py network-sync --network us_ma                                   # again after a region was scored by a new model
```

- Networks: `us_ma`, `us_ny`, `us_wa` (`NETWORK_OSM` in [`cli.py`](cli.py): each network's Geofabrik extract). Another
  state is one more entry there, then a new image (`sh docker-build-push.sh`, `sh cloud-run.sh setup`) so the Cloud Run
  jobs take it too.
- `network-build` needs more memory than Docker Desktop usually has: run it with the local environment
  (`uv run python cli.py network-build --network us_wa`).
- `network-build` reads the whole state's OpenStreetMap file and keeps the largest connected part (islands without a bridge
  drop out). Massachusetts: 6.1 million nodes, 6.4 million edges, 691 tiles, 374 MB, about 5 minutes and 13 GB of memory
  on a laptop. It keeps the regions the network served, with their cells and scores. A new graph numbers the nodes anew:
  restart the API after it (deploy a new revision).
- `network-sync` writes the cells with an aerial tile and every scores file of the regions, per tile, in place of the
  earlier ones (so list every region the network serves), and lists those regions in `network.json`, which is what makes
  the API route them on the network. The first time it also draws the baseline sample: 2,000 scored cells, kept from then
  on (`--resample` draws it again). It writes each model's scores of the sample, for the models that scored all of it.
- After a new model: `score` each region, then `network-sync`. The API colours routes against the model's own yardstick
  (its training predictions), not the baseline sample; the deploy (`src/deployment`) checks that file instead.

## A whole state (`prepare --network`)

Instead of a box, a region can be every cell under the roads of a state's network (made by `network-build`), and nothing
else: no cells away from roads, no graph of its own (the API routes it on the network's tiles once `network-sync` lists it).
Massachusetts: 626,582 cells in 690 chunks.

```sh
sh cloud-run.sh state state_ma us_ma 32          # prepare --network, crop on 32 tasks, finish (and score)
sh cloud-run.sh webp state_ma                     # WebP copies, listed in cells.parquet
python cli.py network-sync --network us_ma --regions city_ma_greater_boston state_ma   # then a new API revision
```

- No cell limit (a box keeps its 250,000): every step holds a state's cells in a few hundred MB, and `score` keeps only
  the scores of each answer (float32).
- Tiles already cut for another region (Greater Boston) come from the shared cache, not from NAIP again.
- `region.json` has `"network"`, the network's name ("Massachusetts") and the box of the cells' centres.
- `outline.json` is the state's shape on the map instead of that box ([`outline.py`](outline.py)): the road cells as their
  resolution-8 parents, merged, holes filled (lakes, forests), widened and simplified by 300 m. Massachusetts: one polygon of
  1,363 points, 28 KB, without the islands (no bridge to their roads). `prepare --network` writes it;
  `python cli.py outline --region state_ma` writes it again. The API passes it on in `GET /regions` (read once per process).

## Bulk building (`bulk.py`)

For whole states. The same tiles and scores as `cli.py`, stored for far less:

| | `cli.py` | `bulk.py` |
|---|---|---|
| Cells from | the state's road network | OpenStreetMap directly (large states need no graph to be cropped) |
| Roads scored | every road of the network | less parking aisles, driveways and dirt tracks |
| Storage | one PNG per tile, WebP copies added later | one pack of WebP tiles per chunk |
| Crop task | 2 vCPU, 8 threads | 1 vCPU, 16 threads |
| Scoring | the online Model Service | a GPU job in half precision (`model-service/batch_score.py`) |

`sh bulk-run.sh` runs the steps on Cloud Run jobs in `us-east4`, against `GREENPATH_BULK_BUCKET`. The online Model
Service does not read that bucket, so these regions have precomputed scores only, no Live scores, and add nothing to its
memory. `cells.parquet` has two more columns, `tile_offset` and `tile_length`, and `tile_path` names the pack.

For large areas, `spot-crop` and `spot-score` run the two long steps on Spot VMs through Google Cloud Batch, for a
fraction of the Cloud Run price. A VM that is taken back is replaced: cropping skips the chunks already done and scoring
continues from the parts saved under `score_parts/`. Once per project: enable the Batch API and give the job's service
account `roles/batch.agentReporter`, `roles/logging.logWriter` and `roles/artifactregistry.reader` on the image
repository. `plan` and `finish` are short and stay on Cloud Run.

## When something fails

- A tile that cannot be read is retried 3 times. If it still fails, only its chunk is marked failed; the other chunks go on,
  and `crop` ends by listing the failed ones. Run `crop` again: finished chunks are skipped, and tiles already cut stay in
  the cache.
- Cells with no imagery at all (no NAIP there, or mostly black) are not failures: they are recorded in `tile_reason` and
  routes treat them as neutral.
- `finish` refuses to write anything while a chunk is missing.
- `prepare` starts a region over (new graph and plan, old chunks dropped; the tiles stay in the cache).
- `crop` splits the chunks between Cloud Run tasks by `CLOUD_RUN_TASK_INDEX` / `CLOUD_RUN_TASK_COUNT` (one task locally).

## Output: `gs://<bucket>/regions/<region>/`

| File | Contents |
|---|---|
| `region.json` | the box, name and time zone (for the advisor), settings, OSM file, NAIP years, counts, dates |
| `plan.parquet` | every cell to crop and its chunk |
| `graph/nodes.parquet`, `edges.parquet`, `restrictions.parquet` | the road graph of the box (none for `--network`: the network's) |
| `outline.json` | `--network` only: the region's shape, a GeoJSON MultiPolygon (lon, lat) that the map draws instead of the box |
| `chunks/<chunk>.parquet` | the result of one chunk (also the resume point) |
| `cells.parquet` | one row per cell: `h3_index, lat, lon, tile_path, tile_ok, tile_reason, naip_item, naip_date, naip_year, nodata_frac`; after `webp` also `tile_path_webp` |
| `scores/<model_run_id>.parquet` | `h3_index` + the 15 scores (0-1), copied to the network by `network-sync` (the Precomputed mode) |
| `raw/<model_run_id>.parquet` | bulk building only: `h3_index` + the model's 15 street and 14 aerial outputs, before w and c mix them into the scores |

Tiles stay in `cache/naip_tiles/154m_256px/` (shared with training), their WebP copies in `cache/naip_tiles_webp95/154m_256px/`; state OSM files in `cache/osm/` (the `-latest` file is
downloaded once: delete it there and in `persistent-folder/osm/` to get newer roads). The newest NAIP imagery is used (2025
for Massachusetts), so tiles can differ from the training ones.

## Notes

- The Model Service reads new regions by itself (it looks for them when asked for cells it does not know, at most once a
  minute). If `score` says it does not know the cells yet, wait a minute and run `score` again.
- The image is built from `src/` because it runs `data-collector/cli.py`, `routing-graph/build_graph.py` and `tiles.py`;
  `Dockerfile.dockerignore` keeps the rest of `src/` out (locally), and `docker-build-push.sh` uploads only those files.
- Scoring renews its ID token every 30 minutes (a token lasts an hour), so large regions can be scored in one run.
