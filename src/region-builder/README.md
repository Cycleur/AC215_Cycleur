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

`--bbox` is `WEST SOUTH EAST NORTH` in degrees; 0.004° is added on every side. Up to 250,000 cells per region.
For a long run keep the Mac awake: `caffeinate -i sh docker-shell.sh cli.py all --region ... --bbox ...`.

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
| `graph/nodes.parquet`, `edges.parquet`, `restrictions.parquet` | the road graph, in the format api-service reads |
| `chunks/<chunk>.parquet` | the result of one chunk (also the resume point) |
| `cells.parquet` | one row per cell: `h3_index, lat, lon, tile_path, tile_ok, tile_reason, naip_item, naip_date, naip_year, nodata_frac` |
| `scores/<model_run_id>.parquet` | `h3_index` + the 15 scores (0-1); the app uses them directly and as the area baseline |

Tiles stay in `cache/naip_tiles/154m_256px/` (shared with training); state OSM files in `cache/osm/` (the `-latest` file is
downloaded once: delete it there and in `persistent-folder/osm/` to get newer roads). The newest NAIP imagery is used (2025
for Massachusetts), so tiles can differ from the training ones.

## Notes

- The Model Service reads new regions by itself (it looks for them when asked for cells it does not know, at most once a
  minute). If `score` says it does not know the cells yet, wait a minute and run `score` again.
- The image is built from `src/` because it runs `data-collector/cli.py` and `routing-graph/build_graph.py`;
  `Dockerfile.dockerignore` keeps the rest of `src/` out.
