"""
Deploy GreenPath's model, api and frontend services to Cloud Run, and check that they work.
The model runs on an L4 GPU in us-east4 and only the API may call it; only the frontend may call the API.
RAG is deployed separately (src/rag-service/deploy).

Run it inside docker-shell.sh, after pushing the image with docker-build-push.sh in the service's folder.
    python cli.py --prepare                              copy the trained model into model-service/artifacts/
    python cli.py --deploy --service model|api|frontend
    python cli.py --test   --service model|api|frontend  add --local to test the local container, --full to really score
"""
import argparse
import io
import json
import os
from pathlib import Path
import shutil
import sys
import time

import gcsfs
import google.auth
import google.auth.transport.requests
import google.oauth2.id_token
import pandas as pd
import requests
from google.api_core.exceptions import NotFound
from google.cloud import run_v2
from google.protobuf.field_mask_pb2 import FieldMask

# Project, region and bucket come from .env (docker-shell.sh passes it in with --env-file)
GCP_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "organic-victory-508017-v9")
GCP_REGION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
BUCKET = os.getenv("GREENPATH_BUCKET", "ac215-notebook")
NETWORKS_BUCKET = os.getenv("NETWORKS_BUCKET", "ac215-bulk-va")  # networks/us, the road network of the whole country
PARENT = f"projects/{GCP_PROJECT}/locations/{GCP_REGION}"

# Which trained model goes into model-service: gs://<bucket>/results/<TRAINING_ID>/final/<RUN_ID>/
TRAINING_ID = "full_v4"
RUN_ID = "dinov2_s-mlp-unfreeze2-multitask-seed42-4d1f72ab-wc1208"     # or "latest" for the run in latest.json
# Datasets whose tiles the model can score. To add a city, add its dataset and redeploy the model.
DATASETS = ["1026_Full_data"]
IMAGE_FORMAT = "webp"     # fetch the WebP copies of the tiles (region-builder webp), a quarter of the PNG size
ARTIFACTS = "../model-service/artifacts"                       # --prepare puts the model here, the image build copies it in
NETWORK_PY = "../model-training/package/trainer/network.py"    # same model code as training, so preprocessing matches
N_TEST = 50          # --test --service model checks this many validation cells
TOLERANCE = 0.01     # training ran in float16 on a GPU, the service runs float32 on CPU, so scores differ a tiny bit
BASELINE_MANIFEST = Path(__file__).resolve().parents[1] / "api-service" / "data" / "baselines" / "manifest.json"
YARDSTICK_MIN_CELLS = 500   # must match MIN_CELLS in api-service/api/yardstick.py

# Per-service settings. invoker is who may call it, "allUsers" for public or else the caller's service account.
# region and tag are only set when they differ from GCP_REGION and latest.
# The model gets up to 6 instances with one L4 each, our quota in us-east4. 8 CPUs and 32 GiB is Cloud Run's recommended
# size for an L4, and the CPUs decode the aerial tiles for the GPU. 8 requests per instance let some batches download
# tiles while the GPU scores others. We tried 16, but an instance is already full at 8, so each batch just took twice
# as long and Cloud Run scaled out later.
# The API is a single instance, so all users share one MODEL_MAX_CONCURRENCY budget. 8 GiB fits the network tiles and
# joined graphs it caches (api/network.py keeps up to 400 tiles, about 1.8 GB, and 3 million graph nodes, about 2 GB)
# with room to spare. Memory is only billed while a request runs.
SERVICES = {
    "model": dict(name="greenpath-model-service", cpu="8", memory="32Gi", max_instances=6, concurrency=8, timeout=300,
                  region="us-east4", gpu="nvidia-l4", tag="gpu",
                  invoker="greenpath-api-service", local_url="http://host.docker.internal:8080"),
    "api": dict(name="greenpath-api-service", cpu="2", memory="8Gi", max_instances=1, concurrency=20, timeout=900,
                invoker="greenpath-frontend", local_url="http://host.docker.internal:9000"),
    "frontend": dict(name="greenpath-frontend", cpu="1", memory="512Mi", max_instances=3, concurrency=20, timeout=1000,
                     invoker="allUsers", local_url="http://host.docker.internal:3000"),
}
UPDATE_PATHS = ["template", "traffic", "ingress", "invoker_iam_disabled", "scaling"]


# A service's own region if it has one (the model is in us-east4), else GCP_REGION
def parent(service):
    return f"projects/{GCP_PROJECT}/locations/{SERVICES[service].get('region', GCP_REGION)}"


def full_name(service):
    return f"{parent(service)}/services/{SERVICES[service]['name']}"


def account(name):
    return f"{name}@{GCP_PROJECT}.iam.gserviceaccount.com"


# --prepare: copy the model we want to deploy into model-service/artifacts/
def prepare(fs):
    run_id = RUN_ID
    if run_id == "latest":
        run_id = json.loads(fs.cat(f"{BUCKET}/results/{TRAINING_ID}/final/latest.json"))["run_id"]
    src = f"{BUCKET}/results/{TRAINING_ID}/final/{run_id}"

    # weights and model info come from the bucket, network.py from the training code
    shutil.rmtree(ARTIFACTS, ignore_errors=True)
    os.makedirs(ARTIFACTS)
    for name in ["best_model.pt", "config.json"]:
        fs.get(f"{src}/{name}", f"{ARTIFACTS}/{name}")
    shutil.copy(NETWORK_PY, f"{ARTIFACTS}/network.py")

    cfg = json.load(open(f"{ARTIFACTS}/config.json"))
    print(f"model: gs://{src}/")
    if "val_mae" in cfg:
        print(f"val MAE {cfg['val_mae']:.4f} · acc ±0.10 {cfg['val_acc10']:.3f} · {len(cfg['targets'])} scores · best epoch {cfg['best_epoch']}")
    else:       # multitask model with street-view and aerial heads, fused into the 15 scores (model-service/fusion.py)
        print(f"val MAE street {cfg['val_sv_mae']:.4f} · aerial {cfg['val_sat_mae']:.4f} · acc ±0.10 street "
              f"{cfg['val_sv_acc10']:.3f} · aerial {cfg['val_sat_acc10']:.3f} · {len(cfg['targets'])} head outputs · "
              f"best epoch {cfg['best_epoch']}")
    print("next: in model-service/, sh docker-shell.sh to try it locally, or sh docker-build-push.sh to push it")


# Environment variables for each service. Upstream URLs are looked up from Cloud Run, never hard-coded
def env_for(service, client, model_concurrency):
    if service == "model":
        return {"GREENPATH_BUCKET": BUCKET, "DATASETS": ",".join(DATASETS), "IMAGE_FORMAT": IMAGE_FORMAT,
                "TORCH_THREADS": SERVICES["model"]["cpu"]}
    if service == "frontend":
        return {"API_SERVICE_URL": client.get_service(name=full_name("api")).uri}
    model = client.get_service(name=full_name("model"))
    # The live model-service must be able to take every call the API may send at once
    budget = model_concurrency * SERVICES["api"]["max_instances"]
    capacity = model.template.scaling.max_instance_count * model.template.max_instance_request_concurrency
    if budget > capacity:
        sys.exit(f"API would send up to {budget} model calls at once but model-service takes only {capacity} "
                 f"(instances x requests per instance). Deploy the model first or lower --model-concurrency.")
    return {"GCP_PROJECT": GCP_PROJECT, "FIREBASE_PROJECT_ID": os.getenv("FIREBASE_PROJECT_ID", GCP_PROJECT),
            "GREENPATH_BUCKET": BUCKET, "NETWORKS_BUCKET": NETWORKS_BUCKET,
            "MODEL_SERVICE_URL": model.uri, "MODEL_MAX_CONCURRENCY": str(model_concurrency),
            "RAG_SERVICE_URL": client.get_service(name=f"{PARENT}/services/greenpath-rag-service").uri,
            "LLM_PROVIDER": "gemini", "GEMINI_MODEL": os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            "GEMINI_LOCATION": os.getenv("GEMINI_LOCATION", "global"),
            # optional, from .env: a separate advisor model tuned to its voice; the parser keeps GEMINI_MODEL
            **{key: os.environ[key] for key in ("ADVISOR_MODEL", "ADVISOR_LOCATION") if os.getenv(key)},
            # optional, from .env: without it the advisor computes sunset times itself
            **({"SUNSETHUE_API_KEY": os.environ["SUNSETHUE_API_KEY"]} if os.getenv("SUNSETHUE_API_KEY") else {}),
            # optional, from .env: without it the advisor cannot check live traffic
            **({"TOMTOM_API_KEY": os.environ["TOMTOM_API_KEY"]} if os.getenv("TOMTOM_API_KEY") else {}),
            # optional, from .env: without it a clicked route shows no street photos (api/street_photos.py)
            **({"MAPILLARY_TOKEN": os.environ["MAPILLARY_TOKEN"]} if os.getenv("MAPILLARY_TOKEN") else {}),
            # optional, from .env: password for the GPU warm-up before live demos (api/gpu_warm.py); without it, no warm-up
            **({"GPU_WARM_PASSWORD": os.environ["GPU_WARM_PASSWORD"]} if os.getenv("GPU_WARM_PASSWORD") else {})}


# The Cloud Run settings for one service, built from SERVICES
def build_service(service, tag, env):
    s = SERVICES[service]
    gpu = s.get("gpu")
    limits = {"cpu": s["cpu"], "memory": s["memory"], **({"nvidia.com/gpu": "1"} if gpu else {})}
    return run_v2.Service(
        # the URL is reachable, but every call is checked against the invoker list (set_access)
        ingress="INGRESS_TRAFFIC_ALL", invoker_iam_disabled=False,
        # service-level cap, same as the revision cap, so the console shows the real limit
        scaling=run_v2.ServiceScaling(min_instance_count=0, max_instance_count=s["max_instances"]),
        template=run_v2.RevisionTemplate(
            # a new revision name on every deploy, so :latest is pulled again and old revisions stay for rollback
            revision=f"{s['name']}-{time.strftime('%Y%m%d-%H%M%S')}",
            service_account=account(s["name"]),
            # 0 instances when idle, so no cost, but the next request waits for a cold start
            scaling=run_v2.RevisionScaling(min_instance_count=0, max_instance_count=s["max_instances"]),
            max_instance_request_concurrency=s["concurrency"],
            timeout={"seconds": s["timeout"]},
            # no spare GPU in a second zone, which needs less quota and costs less
            node_selector=run_v2.NodeSelector(accelerator=gpu) if gpu else None,
            gpu_zonal_redundancy_disabled=True if gpu else None,
            containers=[run_v2.Container(
                # all images are in the us-central1 Artifact Registry; Cloud Run in us-east4 pulls from there too
                image=f"{GCP_REGION}-docker.pkg.dev/{GCP_PROJECT}/greenpath/{s['name']}:{tag or s.get('tag', 'latest')}",
                ports=[run_v2.ContainerPort(container_port=8080)],
                # cpu_idle bills CPU only while a request runs. Cloud Run requires it off with a GPU, so a GPU instance is
                # billed for as long as it is up, though it still scales to 0 when idle. The startup boost speeds up cold starts.
                resources=run_v2.ResourceRequirements(limits=limits, cpu_idle=not gpu, startup_cpu_boost=True),
                env=[run_v2.EnvVar(name=k, value=v) for k, v in env.items()],
            )],
        ),
        traffic=[run_v2.TrafficTarget(type_="TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST", percent=100)],
    )


# Grant the invoker role. Public access is removed unless the service is meant to be public; other bindings are kept.
def set_access(client, name, invoker):
    policy = client.get_iam_policy(request={"resource": name, "options": {"requested_policy_version": 3}})
    for binding in list(policy.bindings):
        if binding.role == "roles/run.invoker":
            binding.members[:] = [m for m in binding.members if m not in ("allUsers", "allAuthenticatedUsers")]
            if not binding.members:
                policy.bindings.remove(binding)
    member = "allUsers" if invoker == "allUsers" else f"serviceAccount:{account(invoker)}"
    binding = next((b for b in policy.bindings if b.role == "roles/run.invoker" and not b.condition.expression), None)
    if binding is None:
        binding = policy.bindings.add(role="roles/run.invoker")
    if member not in binding.members:
        binding.members.append(member)
    client.set_iam_policy(request={"resource": name, "policy": policy})


# --deploy: create or update one service from an image already in Artifact Registry.
# tag defaults to the service's own tag (gpu for the model, latest for the rest), and model_concurrency to as many
# calls as model-service takes at once.
def deploy(service, tag=None, model_concurrency=None):
    if service == "api":
        check_baseline_model()
    client = run_v2.ServicesClient()
    name = full_name(service)
    model_concurrency = model_concurrency or SERVICES["model"]["max_instances"] * SERVICES["model"]["concurrency"]
    config = build_service(service, tag, env_for(service, client, model_concurrency))
    try:
        client.get_service(name=name)
        config.name = name
        operation = client.update_service(service=config, update_mask=FieldMask(paths=UPDATE_PATHS))
        print(f"updating {SERVICES[service]['name']} ...")
    except NotFound:
        operation = client.create_service(parent=parent(service), service=config, service_id=SERVICES[service]["name"])
        print(f"creating {SERVICES[service]['name']} ...")
    result = operation.result()
    set_access(client, name, SERVICES[service]["invoker"])
    if service == "model":
        check_baseline_model()
    print("deployed:", result.uri)
    print(f"next: python cli.py --test --service {service}")


# An ID token for calling a private service. Your gcloud login already carries one; a service account asks for one
def id_token(audience):
    creds, _ = google.auth.default()
    request = google.auth.transport.requests.Request()
    creds.refresh(request)
    return getattr(creds, "id_token", None) or google.oauth2.id_token.fetch_id_token(request, audience)


def service_url(service, local):
    if local:
        return SERVICES[service]["local_url"], {}
    url = run_v2.ServicesClient().get_service(name=full_name(service)).uri
    return url, ({} if service == "frontend" else {"Authorization": f"Bearer {id_token(url)}"})


def check_baseline_model(health=None, local=False, fs=None):
    """Check that Model Service runs the model the routing baselines were built for. Deploy-time only.
    Outside --local, also check the model's yardstick in the bucket."""
    try:
        manifest = json.loads(BASELINE_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Cannot read routing baseline manifest: {BASELINE_MANIFEST}") from error
    if not isinstance(manifest, dict) or any(not isinstance(manifest.get(key), str) or not manifest[key].strip()
                                            for key in ("model_run_id", "training_id")):
        raise RuntimeError("Routing baseline manifest requires non-empty model_run_id and training_id strings")
    if health is None:
        url, headers = service_url("model", local)
        response = requests.get(f"{url}/health", headers=headers, timeout=300)
        response.raise_for_status()
        health = response.json()
    expected = {"run_id": manifest["model_run_id"], "training_id": manifest["training_id"]}
    if not isinstance(health, dict) or any(health.get(key) != value for key, value in expected.items()):
        actual = {key: health.get(key) for key in expected} if isinstance(health, dict) else {}
        raise RuntimeError(f"Routing baseline/model version mismatch: expected {expected}; Model Service /health returned {actual}. "
                           "Deployment is not valid; use a matching model and baseline before proceeding.")
    print(f"PASS: routing baselines match model {expected['run_id']} (training set {expected['training_id']})", flush=True)
    if not local:
        check_yardstick(expected["run_id"], expected["training_id"], fs)


def check_yardstick(run_id, training_id, fs=None):
    """Check the run's predictions.parquet, the yardstick the API measures every ride against (api/yardstick.py).
    It needs every score the Model Service returns; without it every ride with a preference fails."""
    fs = fs or gcsfs.GCSFileSystem(token="google_default")
    src = f"{BUCKET}/results/{training_id}/final/{run_id}"
    if not fs.exists(f"{src}/predictions.parquet"):
        raise RuntimeError(f"Model {run_id} has no predictions.parquet in gs://{src}/, the yardstick the API measures rides "
                           "against. Deployment is not valid.")
    cfg = json.loads(fs.cat(f"{src}/config.json"))
    # a multitask model returns its fused scores, otherwise its plain targets
    targets = cfg["fusion"]["outputs"] if cfg.get("fusion") else cfg["targets"]
    frame = pd.read_parquet(io.BytesIO(fs.cat(f"{src}/predictions.parquet")))
    if missing := [t for t in targets if t not in frame.columns]:
        raise RuntimeError(f"gs://{src}/predictions.parquet has no column {missing[0]}: the yardstick needs the scores the "
                           "Model Service returns. Deployment is not valid.")
    if len(frame) < YARDSTICK_MIN_CELLS:
        raise RuntimeError(f"gs://{src}/predictions.parquet has {len(frame)} cells, the yardstick needs at least "
                           f"{YARDSTICK_MIN_CELLS}. Deployment is not valid.")
    print(f"PASS: model {run_id} has its yardstick ({len(frame):,} validation cells with its {len(targets)} scores)", flush=True)


# --test --service model: the service must reproduce the training-time scores on N_TEST validation cells
def test_model(fs, local):
    url, headers = service_url("model", local)
    health = requests.get(f"{url}/health", headers=headers, timeout=300)
    health.raise_for_status()
    h = health.json()
    check_baseline_model(h, local=local, fs=fs)
    print(f"model {h['run_id']} (training set {h['training_id']}) on {h.get('device', 'cpu')} · {h['cells']:,} cells can be scored")

    expected = pd.read_parquet(io.BytesIO(fs.cat(f"{BUCKET}/results/{h['training_id']}/final/{h['run_id']}/predictions.parquet")))
    expected = expected.sample(N_TEST, random_state=0)
    h3 = expected.cell_id.str.rsplit("_", n=1).str[1]      # cell_id is <area>_<h3>
    r = requests.post(f"{url}/predict", json={"h3_indices": h3.tolist()}, headers=headers, timeout=300)
    r.raise_for_status()
    got = pd.DataFrame([x["scores"] or {} for x in r.json()["results"]], index=expected.index, columns=h["targets"])

    # per cell, the largest difference over the 15 scores; a missing score counts as a mismatch
    diff = (got - expected[h["targets"]]).abs().max(axis=1)
    bad = diff.isna() | (diff > TOLERANCE)
    print(f"{(~bad).sum()}/{len(diff)} cells match the training-time predictions (largest difference {diff.max():.4f}, tolerance {TOLERANCE})")
    if bad.any():
        print("FAIL, mismatched cells:", expected.cell_id[bad].tolist()[:10])
        sys.exit(1)
    print("PASS")


# --test --service api|frontend: the API must stay private and serve TEST_REGION. --full also plans a real ride with
# Gemini and live model scores.
TEST_REGION = "city_ma_greater_boston"
TEST_RIDE = {"origin": {"lat": 42.3736, "lon": -71.1190}, "destination": {"lat": 42.3550, "lon": -71.0655},   # Cambridge Common to Boston Common
             "text": "A shady scenic ride by the water, avoid busy roads"}


def test_app(service, local=False, full=False):
    check_baseline_model(local=local)
    url, headers = service_url(service, local)
    if service == "api" and not local:
        assert requests.get(url, timeout=60).status_code in (401, 403), "API must remain private"
    requests.get(url, headers=headers, timeout=120).raise_for_status()
    token = os.getenv("FIREBASE_ID_TOKEN")
    if not token:
        if full:
            sys.exit("--full requires FIREBASE_ID_TOKEN from a signed-in Firebase user.")
        print(f"{service}: root/IAM passed; set FIREBASE_ID_TOKEN to check authenticated regions and ride history.", flush=True)
        return
    headers = ({"X-Serverless-Authorization": headers["Authorization"]} if service == "api" and not local else {})
    headers["Authorization"] = f"Bearer {token}"
    prefix = "" if service == "api" else "/api"      # the frontend forwards /api/* to the API
    response = requests.get(f"{url}{prefix}/regions", headers=headers, timeout=120)
    response.raise_for_status()
    served = sorted(r["region_id"] for r in response.json()["regions"])
    assert TEST_REGION in served, f"{TEST_REGION} is not served (regions: {served})"
    requests.get(f"{url}{prefix}/rides", headers=headers, timeout=120).raise_for_status()
    print(f"{service}: root, regions and authenticated ride history passed: {', '.join(served)}", flush=True)
    if full:
        response = requests.post(f"{url}{prefix}/route", headers=headers, timeout=960,
                                 json={**TEST_RIDE, "region_id": TEST_REGION, "score_source": "live"})
        response.raise_for_status()
        result = response.json()
        assert result["routes"] and result["routes"][0]["kind"] == "shortest", "No route"
        assert result["cells_scored"] > result["cells_without_score"], "No usable predictions"
        assert result["weights"] and not result["used_fallback"], "Gemini fell back"
        print(f"{service}: full ride passed: {len(result['routes'])} routes, {result['cells_scored']} cells scored live; "
              f"timings_ms={result['timings_ms']}")


def main():
    p = argparse.ArgumentParser(description="GreenPath deployment")
    p.add_argument("--prepare", action="store_true", help="copy the trained model into model-service/artifacts/")
    p.add_argument("--deploy", action="store_true", help="deploy an image that is already pushed")
    p.add_argument("--test", action="store_true", help="check the deployed (or --local) service")
    p.add_argument("--service", choices=SERVICES)
    p.add_argument("--tag", default=os.getenv("APP_IMAGE_TAG"), help="image tag, default gpu for model, latest for the rest")
    p.add_argument("--model-concurrency", type=int, choices=range(1, 101), default=None,
                   help="api only: how many model calls the API sends at once (1-100), default what the model takes at once")
    p.add_argument("--local", action="store_true", help="with --test: test the local container instead of Cloud Run")
    p.add_argument("--full", action="store_true", help="with --test (api, frontend): also plan a ride for real (Gemini, live scores)")
    a = p.parse_args()
    if (a.deploy or a.test) and not a.service:
        p.error("--deploy and --test need --service model|api|frontend")

    fs = gcsfs.GCSFileSystem(token="google_default") if a.prepare or (a.test and a.service == "model") else None
    if a.prepare:
        prepare(fs)
    if a.deploy:
        deploy(a.service, a.tag, a.model_concurrency)
    if a.test:
        test_model(fs, a.local) if a.service == "model" else test_app(a.service, a.local, a.full)


if __name__ == "__main__":
    main()
