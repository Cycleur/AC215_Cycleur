"""
GreenPath region builder: prepares one area for the app. Each step can run on its own.
  prepare  builds the road graph from OpenStreetMap and plans every cell to crop (in the box or under its roads), in
           chunks. With --network instead of --bbox it plans a whole state: every cell under the roads of a network
           from network-build, and no graph of its own. The API routes such a region on the network's tiles
           (network-sync), and the map draws its outline.json, the shape of its road cells, instead of the box.
  crop     crops an aerial tile per cell, chunk by chunk, with data-collector's code and cache. Finished chunks are
           skipped, so after an interruption just run crop again. On Cloud Run each task takes its own chunks.
  finish   joins the chunks into cells.parquet, completes region.json, then scores every cell with the Model Service.
  all      prepare, crop and finish in a row.
  score    scores again, e.g. after a new model. An existing scores file is kept unless --overwrite, and with
           --model RUN_ID nothing is scored unless the Model Service answers with that model. Both checks run first.
  outline  redraws the outline of a whole-state region (prepare --network writes it).
  webp     writes a WebP copy of every usable tile beside the PNG, a quarter of the bytes, for the Model Service.
           A run over the whole region lists them in cells.parquet (tile_path_webp). finish rewrites that file,
           so run webp again after it.
           With --training-id instead of --region it converts the tiles of training/<id>/dataset.parquet.
Output goes to gs://<bucket>/regions/<region>/: region.json, plan.parquet, graph/ (or outline.json), chunks/,
cells.parquet, scores/<model_run_id>.parquet

A network is a state's roads cut into tiles that the API reads as needed (routing-graph/tiles.py), in
gs://<bucket>/networks/<network>/:
  network-build  builds the whole state's road graph from OpenStreetMap (needs 20 GB of memory or more)
  network-sync   syncs the cells and scores of the regions it serves; from then on the API routes them on it

  python cli.py all --region city_ma_cambridge --bbox -71.16 42.35 -71.06 42.40
  python cli.py all --region state_ma --network us_ma
  python cli.py crop --region city_ma_cambridge
  python cli.py outline --region state_ma
  python cli.py webp --region city_ma_cambridge
  python cli.py webp --training-id full_v2
  python cli.py network-build --network us_ma
  python cli.py network-sync --network us_ma --regions city_ma_greater_boston
On Cloud Run (large regions) the same steps run as jobs: see cloud-run.sh.
"""
import argparse, importlib.util, io, json, os, re, sys, threading, time
from collections import Counter
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path

import google.auth, google.auth.exceptions, google.auth.transport.requests, google.oauth2.id_token
import h3, pandas as pd, requests, yaml
from dotenv import load_dotenv, find_dotenv
from shapely.geometry import Point, shape
from timezonefinder import TimezoneFinder

# Reuse the code that made the training data, so tiles and graphs are made the same way
SRC = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("collector", SRC / "data-collector" / "cli.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
sys.path.insert(0, str(SRC / "routing-graph"))
import build_graph, tiles  # noqa: E402
import outline  # noqa: E402
import webp  # noqa: E402

load_dotenv(find_dotenv(usecwd=True))                     # locally from .env; in the container from --env-file
BUCKET = os.environ["GREENPATH_BUCKET"]
CONFIG = yaml.safe_load((SRC / "data-collector" / "configs" / "1026_Full_data.yaml").read_text())   # tile settings of the training data
MARGIN = 0.004            # degrees added on every side, for tiles and road graph alike
CHUNK_RES = 6             # chunks are H3 resolution-6 cells: about 36 km2, up to 2,401 cells each
MAX_CELLS = 250_000
COLS = ["h3_index", "lat", "lon", "tile_path", "tile_ok", "tile_reason", "naip_item", "naip_date", "naip_year", "nodata_frac"]
MODEL_SERVICE = "projects/{project}/locations/us-east4/services/greenpath-model-service"
BATCH, SCORE_WORKERS = 200, 24          # cells per /predict call, calls at a time (6 GPU instances x 8)
# Retry waits for /predict, in seconds (about 8 minutes in all). A cold Model Service answers 429 or 5xx while it
# starts, and Wi-Fi can drop for a while.
RETRY_WAITS = (5, 10, 20, 40, 60, 120, 120, 120)
RETRY_STATUS = (429, 500, 502, 503, 504)
NETWORK_ERRORS = (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError,
                  google.auth.exceptions.TransportError)
SCORES_DIR = Path(__file__).resolve().parent / "tmp" / "scores"   # local copy of every scores file

# The settings the collector's own setup() would make.
c.BUCKET = BUCKET
for k in ("h3_res", "ground_m", "tile_px", "naip_min_year"):
    setattr(c, k.upper(), CONFIG[k])
c.TILE_DIR = f"cache/naip_tiles/{c.GROUND_M}m_{c.TILE_PX}px"

out = lambda region, rel: f"gs://{BUCKET}/regions/{region}/{rel}"


def read_info(region):
    with c.fs.open(out(region, "region.json")) as f:
        return json.load(f)


def write_info(region, info):
    with c.fs.open(out(region, "region.json"), "w") as f:
        json.dump(info, f, indent=2)


def done_chunks(region):
    return {Path(p).stem for p in c.fs.glob(out(region, "chunks/*.parquet"))}


def osm_url(box):
    # Newest Geofabrik extract (usually a US state) that contains the box centre.
    idx = c.gs("cache/osm/geofabrik_index.json")
    if not c.fs.exists(idx):
        with c.fs.open(idx, "w") as f:
            f.write(requests.get("https://download.geofabrik.de/index-v1.json", timeout=120).text)
    centre = Point((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    hits = [(shape(f["geometry"]).area, f["properties"]["urls"]["pbf"]) for f in json.load(c.fs.open(idx))["features"]
            if "/north-america/us/" in f["properties"]["urls"].get("pbf", "") and shape(f["geometry"]).contains(centre)]
    assert hits, "no OpenStreetMap extract covers this box (only the US, like NAIP)"
    return min(hits)[1]


def place_name(lat, lon):
    # e.g. "Boston, Massachusetts" from Photon, for the advisor. None if Photon does not answer.
    try:
        p = requests.get("https://photon.komoot.io/reverse", params={"lat": lat, "lon": lon}, timeout=30,
                         headers={"User-Agent": "GreenPath region-builder"}).json()["features"][0]["properties"]
        return ", ".join(x for x in (p.get("city") or p.get("name"), p.get("state")) if x) or None
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None


def prepare(region, bbox):
    # Starts the region over with a new graph and plan. Earlier chunks are dropped, but their tiles stay cached.
    w, s, e, n = bbox
    box = [w - MARGIN, s - MARGIN, e + MARGIN, n + MARGIN]
    url = osm_url(box)
    nodes, edges, restrictions = build_graph.read_network(c.clip_pbf(c.get_pbf(url), *box), box)
    out_nodes, out_edges, info = build_graph.build_graph(nodes, edges, CONFIG["h3_res"], restrictions=restrictions)
    for name, df in [("nodes", out_nodes), ("edges", out_edges), ("restrictions", info.pop("restrictions"))]:
        df.to_parquet(out(region, f"graph/{name}.parquet"), index=False)

    # Every cell in the box, plus road cells just outside it, so roads crossing the edge stay whole.
    road = {cell for cells in out_edges.cells for cell in cells}
    plan = c.full_grid(box)
    extra = sorted(road - set(plan.h3_index))
    plan = pd.concat([plan, pd.DataFrame([(h, *h3.cell_to_latlng(h)) for h in extra], columns=plan.columns)], ignore_index=True)
    plan["chunk"] = [h3.cell_to_parent(h, CHUNK_RES) for h in plan.h3_index]
    assert len(plan) <= MAX_CELLS, f"{len(plan):,} cells is too many: split the region"
    if c.fs.exists(out(region, "chunks")):
        c.fs.rm(out(region, "chunks"), recursive=True)
    plan.to_parquet(out(region, "plan.parquet"), index=False)

    lat, lon = (s + n) / 2, (w + e) / 2
    write_info(region, {"region": region, "name": place_name(lat, lon) or region,
                        "timezone": TimezoneFinder().timezone_at(lat=lat, lng=lon), "bbox": bbox, "margin": MARGIN,
                        "h3_res": CONFIG["h3_res"], "tile": c.TILE_DIR, "naip_min_year": CONFIG["naip_min_year"],
                        "osm": url.rsplit("/", 1)[-1], "cells": len(plan), "chunks": int(plan.chunk.nunique()),
                        "road_cells": len(road), "graph": {"nodes": len(out_nodes), "edges": len(out_edges),
                                                           "km": round(out_edges.length_m.sum() / 1000, 1)},
                        "prepared_at": c.now()})
    print(f"{region}: graph {len(out_edges):,} edges; {len(plan):,} cells in {plan.chunk.nunique()} chunks", flush=True)


def prepare_network(region, network):
    # A whole state: the plan is just the cells under its network's roads, with no graph of its own; the API routes it
    # on the network's tiles once network-sync lists it. No cell limit, since a state's road cells (Massachusetts has
    # 626,582 in 690 chunks) fit in a few hundred MB at every step.
    meta = tiles._read_json(f"{network_out(network)}/network.json")
    road = tiles.road_cells(network_out(network))
    plan = pd.DataFrame([(h, *h3.cell_to_latlng(h)) for h in road], columns=["h3_index", "lat", "lon"])
    plan["chunk"] = [h3.cell_to_parent(h, CHUNK_RES) for h in plan.h3_index]
    if c.fs.exists(out(region, "chunks")):
        c.fs.rm(out(region, "chunks"), recursive=True)
    plan.to_parquet(out(region, "plan.parquet"), index=False)

    bbox = [float(plan.lon.min()), float(plan.lat.min()), float(plan.lon.max()), float(plan.lat.max())]   # of the cell centres
    lat, lon = (bbox[1] + bbox[3]) / 2, (bbox[0] + bbox[2]) / 2
    write_info(region, {"region": region, "name": meta["name"], "network": network,
                        "timezone": TimezoneFinder().timezone_at(lat=lat, lng=lon), "bbox": bbox, "margin": 0,
                        "h3_res": CONFIG["h3_res"], "tile": c.TILE_DIR, "naip_min_year": CONFIG["naip_min_year"],
                        "osm": meta.get("source"), "cells": len(plan), "chunks": int(plan.chunk.nunique()),
                        "road_cells": len(plan), "graph": meta["graph"], "prepared_at": c.now()})
    print(f"{region}: the roads of {network} ({meta['graph']['km']:,} km); {len(plan):,} cells in {plan.chunk.nunique()} chunks", flush=True)
    write_outline(region, plan.h3_index)


def write_outline(region, cells=None):
    # outline.json is the shape of the region's road cells, which the map draws instead of the box.
    if cells is None:
        assert read_info(region).get("network"), f"{region} is made from a box: the map draws the box, it has no outline"
        cells = pd.read_parquet(out(region, "plan.parquet"), columns=["h3_index"]).h3_index
    geometry = outline.outline(cells)
    with c.fs.open(out(region, "outline.json"), "w") as f:
        json.dump(geometry, f)
    print(f"{region}: outline of {len(geometry['coordinates'])} polygon(s), "
          f"{sum(len(p[0]) for p in geometry['coordinates']):,} points -> {out(region, 'outline.json')}", flush=True)


def crop(region):
    plan = pd.read_parquet(out(region, "plan.parquet"))
    task, tasks = int(os.getenv("CLOUD_RUN_TASK_INDEX", 0)), int(os.getenv("CLOUD_RUN_TASK_COUNT", 1))
    mine = sorted(set(plan.chunk))[task::tasks]                 # every n-th chunk, so Cloud Run tasks never share one
    todo = [chunk for chunk in mine if chunk not in done_chunks(region)]
    c.catalog = c.pystac_client.Client.open(c.STAC_URL, modifier=c.planetary_computer.sign_inplace)
    print(f"{region}: task {task + 1}/{tasks} has {len(todo)} of its {len(mine)} chunks to crop", flush=True)
    failed = []
    for i, chunk in enumerate(todo, 1):
        started = time.time()
        cells = plan[plan.chunk == chunk].reset_index(drop=True).assign(area_id=chunk)
        c.RUN = [{"area_id": chunk, "bbox": [float(cells.lon.min()), float(cells.lat.min()), float(cells.lon.max()), float(cells.lat.max())]}]
        items, near = c.find_naip(cells)
        c.crop_tiles(cells, items, near)
        if c.step_status(chunk, "naip") == "complete":
            cells[COLS].to_parquet(out(region, f"chunks/{chunk}.parquet"), index=False)
        else:
            failed.append(chunk)                                # a network problem, left for the next run
        took = time.time() - started
        print(f"{region}: task {task + 1}/{tasks}, chunk {i}/{len(todo)} {'FAILED' if failed and failed[-1] == chunk else 'done'}: "
              f"{len(cells):,} cells in {took:.0f} s ({len(cells) / took:.1f}/s)", flush=True)
    assert not failed, f"{len(failed)} chunks failed: run crop again, it only does the missing ones"


def finish(region):
    plan = pd.read_parquet(out(region, "plan.parquet"), columns=["h3_index", "chunk"])
    chunks = set(plan.chunk)
    missing = chunks - done_chunks(region)
    assert not missing, f"{len(missing)} of {len(chunks)} chunks are not cropped yet: run crop (again)"
    files = [p for p in c.fs.glob(out(region, "chunks/*.parquet")) if Path(p).stem in chunks]
    cells = pd.concat([pd.read_parquet(io.BytesIO(b)) for b in c.fs.cat(files).values()], ignore_index=True)
    assert cells.h3_index.is_unique and len(cells) == len(plan), "the chunks do not match the plan: run prepare again"
    cells.to_parquet(out(region, "cells.parquet"), index=False)

    info = read_info(region)
    if info.get("network"):                               # with prepare --network every planned cell is under a road
        road = set(plan.h3_index)
    else:
        road = {h for hs in pd.read_parquet(out(region, "graph/edges.parquet"), columns=["cells"]).cells for h in hs}
    usable = set(cells.h3_index[cells.tile_ok])
    info.update(cells_with_tile=len(usable), road_cells_with_tile=len(road & usable),
                naip_years=sorted(int(y) for y in cells.naip_year.dropna().unique()), finished_at=c.now())
    write_info(region, info)
    print(json.dumps(info, indent=2), flush=True)
    score(region, overwrite=True)        # new cells, so new scores


def model_url():
    # MODEL_SERVICE_URL is set on the Cloud Run jobs; elsewhere ask Cloud Run for the live service's address.
    if os.getenv("MODEL_SERVICE_URL"):
        return os.environ["MODEL_SERVICE_URL"]
    creds, _ = google.auth.default()
    name = MODEL_SERVICE.format(project=os.environ["GOOGLE_CLOUD_PROJECT"])
    return google.auth.transport.requests.AuthorizedSession(creds).get(f"https://run.googleapis.com/v2/{name}").json()["uri"]


_token = {"at": 0.0, "headers": {}}


def auth(url):
    # ID token for the Model Service, from your gcloud login or the job's service account. Tokens last an hour, so
    # long runs fetch a new one every 30 minutes.
    if time.time() - _token["at"] > 1800:
        creds, _ = google.auth.default()
        creds.refresh(google.auth.transport.requests.Request())
        token = getattr(creds, "id_token", None) or google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), url)
        _token.update(at=time.time(), headers={"Authorization": f"Bearer {token}"})
    return _token["headers"]


def predict(url, ids):
    # Retries 429, 5xx and network errors after RETRY_WAITS; any other error, such as 401 or 404, is raised at once.
    for pause in (*RETRY_WAITS, None):
        try:
            r = requests.post(f"{url}/predict", json={"h3_indices": ids}, headers=auth(url), timeout=300)
        except NETWORK_ERRORS as e:
            if pause is None:
                raise
            print(f"  /predict: {type(e).__name__}, trying again in {pause} s", flush=True)
        else:
            if r.status_code not in RETRY_STATUS or pause is None:
                r.raise_for_status()
                return r.json()
        time.sleep(pause)


def predict_batch(url, ids):
    # One /predict call, kept compact right away since a whole state takes 3,000 calls.
    # Returns (run_id, count per status, float32 scores of the cells scored).
    answer = predict(url, ids)
    ok = [r for r in answer["results"] if r["status"] == "ok"]
    scores = pd.DataFrame([r["scores"] for r in ok], dtype="float32")
    scores.insert(0, "h3_index", [r["h3_index"] for r in ok])
    return answer["run_id"], Counter(r["status"] for r in answer["results"]), scores


def model_run(url):
    # run_id of the model the service scores with. A cold start loads the model first, which takes a few minutes.
    r = requests.get(f"{url}/health", headers=auth(url), timeout=600)
    r.raise_for_status()
    return r.json()["run_id"]


def score(region, overwrite=False, model=None):
    # Both checks run before any cell is scored: the model must be the one asked for, and its scores file must not
    # exist yet unless overwrite. That way pointing at the wrong service never replaces older scores.
    cells = pd.read_parquet(out(region, "cells.parquet"), columns=["h3_index", "tile_ok"])
    ids = cells.h3_index[cells.tile_ok].tolist()
    url = model_url()
    run_id = model_run(url)
    target = out(region, f"scores/{run_id}.parquet")
    if model and run_id != model:
        raise SystemExit(f"{region}: the Model Service at {url} scores with {run_id}, not {model}: nothing scored")
    if not overwrite and c.fs.exists(target):
        raise SystemExit(f"{region}: {target} is already there: nothing scored (--overwrite scores it again)")
    batches = [ids[i:i + BATCH] for i in range(0, len(ids), BATCH)]
    print(f"{region}: scoring {len(ids):,} cells in {len(batches)} batches at {url}", flush=True)
    answers = run_batches(region, url, batches)
    status = dict(sum((a[1] for a in answers), Counter()))
    assert "not_downloaded" not in status, (
        f"the Model Service does not know {status['not_downloaded']:,} of these cells yet ({status}). It looks for new "
        "regions at most once a minute: wait a minute, then run score again")
    runs = sorted({a[0] for a in answers})
    assert runs == [run_id], f"the Model Service changed model during the run ({run_id} at the start, then {runs}): run score again"
    scores = pd.concat([a[2] for a in answers], ignore_index=True)
    # Save a local copy first, so a failed or hung upload loses nothing; it can go up later with gcloud storage cp.
    local = SCORES_DIR / region / f"{run_id}.parquet"
    local.parent.mkdir(parents=True, exist_ok=True)
    scores.to_parquet(local, index=False)
    tiles._write_bytes(local.read_bytes(), target)
    print(f"{region}: {len(scores):,} of {len(ids):,} cells scored by {run_id}", flush=True)


def run_batches(region, url, batches):
    # Answers in batch order, SCORE_WORKERS calls at a time, with progress about every 5%. Once a call fails for good,
    # the calls not started yet are cancelled, so a failed run stops in minutes instead of scoring the rest.
    started, finished, lock = time.time(), [0], threading.Lock()
    every = max(1, len(batches) // 20)

    def progress(future):
        if future.cancelled() or future.exception():
            return
        with lock:
            finished[0] += 1
            n = finished[0]
        if n % every == 0 or n == len(batches):
            print(f"{region}: {n:,} of {len(batches):,} batches ({n / len(batches):.0%}) in {(time.time() - started) / 60:.1f} min",
                  flush=True)

    with ThreadPoolExecutor(SCORE_WORKERS) as ex:
        futures = [ex.submit(predict_batch, url, b) for b in batches]
        for f in futures:
            f.add_done_callback(progress)
        try:
            wait(futures, return_when=FIRST_EXCEPTION)
        except BaseException:          # Ctrl-C: stop once the calls already running end
            for f in futures:
                f.cancel()
            raise
        failed = next((f for f in futures if f.done() and not f.cancelled() and f.exception()), None)
        if failed:
            cancelled = sum(f.cancel() for f in futures)
            print(f"{region}: a batch failed ({type(failed.exception()).__name__}); {cancelled:,} batches not started are "
                  "cancelled, nothing is written", flush=True)
            raise failed.exception()
    return [f.result() for f in futures]


NETWORK_OSM = {"us_ma": "massachusetts", "us_ny": "new-york", "us_wa": "washington"}   # network -> Geofabrik extract under north-america/us/
network_out = lambda network: f"gs://{BUCKET}/networks/{network}"


def network_build(network, out=None, pbf=None):
    # Builds the largest connected part of the state's roads, in tiles. Served regions keep their cells and scores,
    # which do not depend on the graph. A new graph renumbers the nodes, so restart the API afterwards.
    out = out or network_out(network)
    url = f"https://download.geofabrik.de/north-america/us/{NETWORK_OSM[network]}-latest.osm.pbf"
    pbf = pbf or c.get_pbf(url)
    cached = c.gs(f"cache/osm/{Path(pbf).name}")
    osm_date = c.fs.info(cached)["updated"][:10] if c.fs.exists(cached) else time.strftime("%Y-%m-%d", time.gmtime(os.path.getmtime(pbf)))
    started = time.time()
    print(f"{network}: reading all of {pbf} (20 GB of memory or more)", flush=True)
    nodes, edges, restrictions = build_graph.read_network(pbf, None)
    print(f"{network}: OSM {len(nodes):,} nodes, {len(edges):,} segments in {time.time() - started:.0f} s; building the graph", flush=True)
    out_nodes, out_edges, info = build_graph.build_graph(nodes, edges, CONFIG["h3_res"], restrictions=restrictions)
    del nodes, edges
    print(f"{network}: graph {len(out_nodes):,} nodes, {len(out_edges):,} edges ({info['dropped_by_component']:,} edges "
          f"outside the largest connected part) in {time.time() - started:.0f} s; writing tiles", flush=True)
    try:
        old = tiles._read_json(f"{out}/network.json")
    except FileNotFoundError:
        old = {}
    meta = tiles.write_graph(out, network, out_nodes, out_edges, info.pop("restrictions"), regions=old.get("regions", ()),
                             name=NETWORK_OSM[network].replace("-", " ").title(), source=f"{Path(pbf).name} ({osm_date})")
    meta.update({k: old[k] for k in ("cells", "scores", "baselines", "cell_tiles", "score_tiles", "synced_at") if k in old})
    tiles._write_json(meta, f"{out}/network.json")
    print(f"{network}: {len(meta['tiles'])} tiles, {meta['graph']['km']:,} km of road, in {time.time() - started:.0f} s -> {out}. "
          f"Next: network-sync (regions now: {meta['regions'] or 'none'})", flush=True)


def network_sync(network, regions=None, out=None, regions_root=None, resample=False):
    # Replaces the per-tile cells and scores with those of these regions (default: the ones it serves now), plus each
    # model's scores of the baseline sample, which is drawn once and kept unless resample.
    out = out or network_out(network)
    root = regions_root or f"gs://{BUCKET}/regions"
    regions = regions or tiles._read_json(f"{out}/network.json")["regions"]
    meta = tiles.sync(out, [f"{root}/{r}" for r in regions], resample)
    print(f"{network}: regions {meta['regions']}, {meta['cells']:,} cells with a tile, scores {meta['scores']}, "
          f"baselines {meta['baselines']} -> {out}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=["prepare", "crop", "finish", "all", "score", "outline", "webp", "network-build", "network-sync"])
    p.add_argument("--region", help="area name: lowercase letters, digits and _, e.g. city_ma_cambridge")
    p.add_argument("--training-id", help="webp: a training set (training/<id>/) instead of a region")
    p.add_argument("--bbox", nargs=4, type=float, metavar=("WEST", "SOUTH", "EAST", "NORTH"), help="for prepare and all")
    p.add_argument("--network", choices=sorted(NETWORK_OSM),
                   help="for network-build and network-sync; prepare and all: a whole state's road cells instead of --bbox")
    p.add_argument("--regions", nargs="+", help="network-sync: the regions the network serves (default: the ones it lists)")
    p.add_argument("--out", help="network-build, network-sync: another folder than gs://<bucket>/networks/<network> (local or gs://)")
    p.add_argument("--pbf", help="network-build: a local OSM file instead of the cached state extract")
    p.add_argument("--regions-root", help="network-sync: where the region folders are (default gs://<bucket>/regions)")
    p.add_argument("--resample", action="store_true", help="network-sync: draw the baseline sample again")
    p.add_argument("--model", help="score: the model's run_id; nothing is scored if the Model Service answers with another")
    p.add_argument("--overwrite", action="store_true", help="score: score again a model whose scores file is already there")
    a = p.parse_args()
    if a.step.startswith("network-"):
        if not a.network:
            p.error("--network is needed")
        if any(not re.fullmatch(r"[a-z0-9_]+", r) for r in a.regions or ()):
            p.error("--regions: lowercase letters, digits and _ only")
        if a.step == "network-build":
            network_build(a.network, a.out, a.pbf)
        else:
            network_sync(a.network, a.regions, a.out, a.regions_root, a.resample)
        return
    task = int(os.getenv("CLOUD_RUN_TASK_INDEX", 0)), int(os.getenv("CLOUD_RUN_TASK_COUNT", 1))
    if a.step == "webp" and a.training_id:     # each Cloud Run task converts its own share
        webp.convert_training(f"gs://{BUCKET}", a.training_id, *task, log=lambda line: print(line, flush=True))
        return
    if not (a.region and re.fullmatch(r"[a-z0-9_]+", a.region)):
        p.error("--region: lowercase letters, digits and _ only")
    if a.step in ("prepare", "all") and a.bbox and a.network:
        p.error("--bbox or --network, not both")
    if a.step in ("prepare", "all") and not a.network and not (a.bbox and a.bbox[0] < a.bbox[2] and a.bbox[1] < a.bbox[3]):
        p.error("--bbox WEST SOUTH EAST NORTH (west < east, south < north) or --network is needed")
    if a.step in ("prepare", "all"):
        prepare_network(a.region, a.network) if a.network else prepare(a.region, a.bbox)
    if a.step in ("crop", "all"):
        crop(a.region)
    if a.step in ("finish", "all"):
        finish(a.region)
    if a.step == "score":
        score(a.region, a.overwrite, a.model)
    if a.step == "outline":
        write_outline(a.region)
    if a.step == "webp":         # each Cloud Run task converts its own share; one task also writes tile_path_webp
        webp.convert(f"gs://{BUCKET}", a.region, *task, log=lambda line: print(line, flush=True))


if __name__ == "__main__":
    main()
