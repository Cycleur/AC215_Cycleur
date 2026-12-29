# Deployment

Two ways to run GreenPath, from the same deployment container (`sh docker-shell.sh`):
[Cloud Run](#cloud-run), one service at a time, or [Kubernetes on GKE](#kubernetes-on-gke), the whole app in one cluster.

## Cloud Run

One tool for the three Cloud Run services we deploy: `model` (model-service), `api` (api-service), `frontend`.
RAG is deployed separately (`src/rag-service/deploy`). Settings for each service are in the `SERVICES` table in `cli.py`.

| service | region | who can call it | instances | requests per instance | CPU / memory |
|---|---|---|---|---|---|
| model | us-east4 | api-service only | 0-6, one L4 GPU each | 8 | 8 / 32 GiB |
| api | us-central1 | frontend only | 0-1 | 20 | 2 / 8 GiB |
| frontend | us-central1 | everyone | 0-3 | 20 | 1 / 512 MiB |

The API sends at most `--model-concurrency` model calls at once (default: what model-service takes, 6 instances x 8 = 48). `--deploy --service api` refuses to deploy if the live model-service cannot take that many, so deploy the model first.
The model image is `:gpu` by default; `--tag latest` deploys the old CPU image.

Routing baselines are versioned by `src/api-service/data/baselines/manifest.json`.
The deployment CLI compares its `model_run_id` and `training_id` with Model Service `/health`
before deploying the API, after deploying the model, and during `--test` validation.
A missing/invalid manifest, unavailable health endpoint, or version mismatch fails the command;
a model mismatch after rollout means that rollout is not considered valid. No per-request check is added.
For cloud deploys it also checks that the model's yardstick is in the bucket: `predictions.parquet` in the model's training
run, with the scores the Model Service returns (`check_yardstick`). The API measures every ride against it.

```sh
# Mac: push the image of the service you changed
cd src/model-service && sh docker-build-push.sh        # builds in Cloud Build; or src/api-service, src/frontend
# Mac: open the tool
cd src/deployment && sh docker-shell.sh
# in the container
python cli.py --prepare                          # model only: copy the trained model into model-service/artifacts/ (before pushing)
python cli.py --deploy --service model
python cli.py --test --service model             # 50 validation cells must match training (--local: local container)
python cli.py --deploy --service api && python cli.py --test --service api --full
python cli.py --deploy --service frontend && python cli.py --test --service frontend
```

First time only: enable the Cloud Run Admin API and the Cloud Build API, create the service accounts `greenpath-model-service` (Storage Object Viewer on the bucket), `greenpath-api-service` (Vertex AI User, Storage Object Viewer on that bucket and on `NETWORKS_BUCKET`) and `greenpath-frontend`, and get the Cloud Run quota of 6 NVIDIA L4 GPUs without zonal redundancy in us-east4.

### GPU warm-up for live demos

Live scores use the GPUs that happen to be up (usually one: a new one needs about 40 s). In the app, Settings → Scores Live →
GPUs → Warm up 6 (password `GPU_WARM_PASSWORD` from `.env`, passed to the API by `--deploy --service api`) sets the Model
Service's service-level minimum to 6 (no new revision). It goes back to 0 3 hours later (long enough for a talk), or when
Medium or Precomputed is chosen; Cloud Run then stops the idle GPUs within a few minutes. See `api-service/api/gpu_warm.py`.

Presentation mode (Help → Presentation mode, no password) warms every other service for 3 hours: the areas list, the roads
and scores around the middle of the map, and the knowledge base (rag-service and its Chroma, about 21 s from cold). The
every-minute check below asks the knowledge base again every 4 minutes while it is on, so Cloud Run keeps rag-service up;
the check itself keeps the frontend and the API up. No Cloud Run setting is changed. See `api-service/api/showcase.py`.

First time only, from the Mac (`P` = `GOOGLE_CLOUD_PROJECT`): let the API change the Model Service's minimum, and call the
check every minute (Cloud Scheduler, through the public frontend; the check can only turn GPUs off):

```sh
gcloud run services add-iam-policy-binding greenpath-model-service --project $P --region us-east4 --member serviceAccount:greenpath-api-service@$P.iam.gserviceaccount.com --role roles/run.developer
gcloud iam service-accounts add-iam-policy-binding greenpath-model-service@$P.iam.gserviceaccount.com --project $P --member serviceAccount:greenpath-api-service@$P.iam.gserviceaccount.com --role roles/iam.serviceAccountUser
gcloud services enable cloudscheduler.googleapis.com --project $P
gcloud scheduler jobs create http greenpath-gpu-tick --project $P --location us-central1 --schedule "* * * * *" --uri https://<frontend URL>/api/gpu/tick --http-method POST --headers Content-Type=application/json --message-body '{}'
```

To turn them off by hand: `gcloud run services update greenpath-model-service --region us-east4 --min 0`. A minimum set by
hand to anything above 0 is set back to 0 by the next check.

### Monitoring

Every service prints one JSON line per request or event (`api/logging.py`: path, status, latency, `request_id`, and for
routes the cells, batches and timings). Cloud Run sends these lines to Cloud Logging, and the monitoring only counts them:
each log-based metric in `monitoring/metrics/` counts the lines that match its filter or collects one number from them, and the dashboard
**Cycleur System Health** (`monitoring/dashboard.json`) draws them per hour. Create or update all of it in the container:

```sh
./scripts/monitoring.sh
```

| Chart | Answers | Counted from |
|---|---|---|
| Frontend Uptime | Does the site open? | the uptime check on the home page, every 5 minutes |
| Failure Rate (route / advisor / other API) | Do requests fail on our side? | API lines with status ≥ 500, or a stream that ended with a 5xx error event; `/gpu` polling and unknown addresses left out |
| Gemini Fallback Rate | Did Gemini fail to read the wish? | `/route/stream` and `/route` lines with `used_fallback` |
| Model Batches With Missing Images | Is the model asked for cells it cannot score? | Model Service `prediction_completed` lines with `unscored_count > 0` |
| Advisor Data Sources That Failed | Which outside source is down or slow? | `advisor_tool_failed` lines, by tool (weather, sunset, elevation, knowledge, traffic) |
| Recent Warnings & Errors | What went wrong? | every WARNING or ERROR line of the API, Model and RAG services |
| Requests by Feature | How busy is it? | API lines of the app's own features, by the first part of the path; health checks, `/gpu` and unknown addresses left out |
| Typical Wait, Slowest 5% of Waits | How long do riders wait? | `latency_ms` of plans, changes and advisor answers that succeed |
| Gemini Calls by Task, Calls That Failed, Tokens | How much is Gemini used, and does it fail? | `llm_request` lines |
| Routing Compute Time | How heavy is a route? | `cpu_ms` of route lines |
| Scenic Plans: Precomputed or Live Scores | How often is the GPU asked? | `/route/stream` lines that found routes, by `score_source` |
| Places Scored by the Model, Model GPU Time per Batch | How heavy is the model? | Model Service `prediction_completed` lines |
| CPU, Memory, Instances | Are the servers short of capacity? | Cloud Run's own metrics |

Two alerts (`monitoring/alerts/`) email `ALERT_EMAIL` from `.env`: the home page fails from two or more regions for 10
minutes, or more than 20% of route or advisor requests fail within 15 minutes (with little traffic, one failure can be
enough). Without `ALERT_EMAIL` the script skips them.

To follow one failure: open it in Recent Warnings & Errors, copy its `request_id`, and search Logs Explorer for
`jsonPayload.request_id="…"`: the API, Model Service and RAG lines of that request appear together. A metric counts from
the moment it is created, not backwards; with little traffic, look at the last 7 days. Waits and compute times
cover the 24 hours before each point, so a few requests still draw a line.

A new API feature (a new first part of the path) must be added to the list in `cycleur_api_requests.json`,
`cycleur_api_failures.json` and the Requests by Feature chart; `tests/test_monitoring.py` fails until it is.

Usage and cost are in the same logs: `llm_request` lines hold the tokens and latency of each Gemini call, and
`model_inference` lines the cells and compute time of each scoring. Fields and outcomes:
[docs/privacy-analytics.md](../../docs/privacy-analytics.md#operational-logs). The charts cover all traffic, without identities.

### Firestore rules and analytics

`firestore/firestore.rules` closes Firestore to every client; no script here deploys it. The rules, the Google Analytics setup and the
daily job that erases withdrawn analytics (`python -m api.erasure`, not scheduled yet) are described in [docs/privacy-analytics.md](../../docs/privacy-analytics.md#firestore-rules).

### Console: who uses it

`console/` is a small read-only page for the team, on your own computer only (`http://localhost:8095`):

```sh
./console/console.sh            # from src/deployment, on your computer (not in the container); docker stop cycleur-console
```

| Panel | Read from |
|---|---|
| Using it now (something done in the last 15 minutes), the last hour, the last day | Firestore update times of rides and advisor questions, and Firebase sign-in and token refresh times |
| Accounts (guests hidden unless ticked) | Firebase Auth; password hashes are dropped as they are read |
| Every advisor question and route wish, by rider; the answer on request | Firestore `advisor_turns` and `rides`; an answer is one `messages` read |
| Routes and advisor answers in the last hour: count, median and 95th percentile time, failures (GKE and Cloud Run) | Cloud Logging, the API's own lines |
| Nodes, pods ready, restarts, CPU and memory | `kubectl` against the GKE control plane |

It runs in the deployment image with your gcloud login (read-only mount) and `.local/kubeconfig`; the port is published
on 127.0.0.1 only. It never calls the API or the pods that serve riders and makes only reads, so it does not slow a ride.
Each refresh reads every user, ride and question document once (about 530 today, a few cents a day); the page refreshes
every 2 minutes while it is in front. Riders' text is shown as text, never as HTML. It shows email addresses and
everything riders asked: keep it on your computer and do not deploy it. The app's Privacy text (`LegalDialog.jsx`, "What our
team can see") tells riders this; update it when the console shows something new.

## Kubernetes on GKE

The same images on a GKE cluster, built the way the Kubernetes tutorial builds it: Pulumi for the cloud pieces,
plain YAML for the workloads. GKE serves precomputed scores only: it has no L4 quota, so the frontend hides live
scores (`LIVE_SCORES=off`) and one CPU model pod is kept for the structure.

| In the cluster (namespace `greenpath`) | Copies | Where | What it is |
|---|---|---|---|
| `frontend` | 2–4 (HPA) | web pool | The page (Next.js); forwards the other `/api/*` calls to the API. Reached from outside through the Gateway |
| `api-service` | 7–56 (HPA) | api pool, 7 per node, 1–8 nodes | Reads the ride with Gemini, plans the routes. One route at a time per pod, so up to 56 at once (an event of a hundred people or more). Route requests come straight from the Gateway, one rider to one pod |
| `model-service` | 1 | model pool | Scores the cells on 3 CPUs (only for live scores, which are hidden here) |
| `rag-service` | 2–4 (HPA) | web pool | Answers questions with Gemini and Chroma |
| `vector-db` | 1 | web pool | Chroma; restores the knowledge from Cloud Storage when it starts, as on Cloud Run |

Run everything in the deployment container. First time only: push the model image with
`src/model-service/docker-build-push.sh` (the cluster uses its `:gpu` image).

```sh
# The static IP for the Gateway and its HTTPS certificate (once)
cd /app/src/deployment/deploy_base && pulumi stack select dev --create && pulumi up --stack dev -y
# Build and push frontend, api, rag and chroma (tagged by a hash of their files); pin the model image
cd /app/src/deployment/deploy_images && pulumi stack select dev --create && pulumi up --stack dev -y
# The network, the cluster and its three node pools (web 3 x e2-standard-2, api 1-8 x n2-standard-8 with the
# cluster autoscaler, model 1 x e2-standard-4), about 10 minutes
cd /app/src/deployment/deploy_k8s && pulumi stack select dev --create && pulumi up --stack dev -y
# Apply k8s/gke with your project's settings and the pinned images, wait, let Firebase sign-in accept the app's
# address, and print it (https://<the IP with dashes>.sslip.io)
cd /app/src/deployment && ./scripts/deploy-k8s.sh
# Before an event: every API pod plans a few rides of the area once, so no rider waits for the network to load
./scripts/warm-api.sh regions
./scripts/warm-api.sh <region_id> <lat,lon> <lat,lon> [<lat,lon> <lat,lon> ...]
```

Watch it with `kubectl -n greenpath get pods -o wide`: idle, 13 pods, with the 7 API pods on one api node.

The app is served over HTTPS at `https://<the IP with dashes>.sslip.io` (sslip.io answers that name with the IP, so no
domain of our own is needed); plain http redirects there. Browsers give a page the rider's location only over https.
Google issues the certificate (deploy_base, Certificate Manager) and renews it every 90 days by answering for the name on
the load balancer, so only while the cluster runs: if the cluster was down long enough for it to expire, the first bring-up
waits up to an hour for a new one (`deploy-k8s.sh` says so). The certificate and the IP stay when the cluster is destroyed.

Each API pod may use up to 8 GiB while it plans a long ride (about 1 GB per million road nodes); the API refuses a ride
over 4 million nodes (about 140 km across Massachusetts, `NETWORK_MAX_RIDE_NODES` in `api/network.py`) with a sentence
the app shows. The quotas this needs are
in `deploy_k8s/create_cluster.py` (all within the project's defaults: E2 10 of 24 CPUs, N2 64 of 200, 12 nodes of 24).

| File | What it does |
|---|---|
| `deploy_base/__main__.py` | The Gateway's static IP and its HTTPS certificate for `<the IP with dashes>.sslip.io` (the image registry already exists) |
| `deploy_images/__main__.py` | Builds and pushes the images, tagged by a hash of their files; pins the model's `:gpu` image |
| `deploy_k8s/` | The network, Cloud NAT, the cluster, its web, api and model node pools, and Workload Identity |
| `k8s/base/` | The five workloads, the same on every cluster |
| `k8s/gke/gateway.yaml` | The Gateway: one public address over HTTPS (http redirects); route requests to the API (a cookie keeps a rider on one pod), the rest to the frontend; a 15-minute timeout |
| `k8s/base/autoscaling.yaml` | The HPAs: api-service 7–56 copies, frontend and rag-service 2–4, by CPU |
| `scripts/deploy-k8s.sh` | Pins the images and your settings in an overlay (`.local/`), then applies `k8s/gke` |
| `scripts/ci-deploy-k8s.sh` | The same for CI: reads the settings back from the running cluster and applies the new images |
| `scripts/warm-api.sh` | Warms each API pod directly (the Gateway would reach only a few): it plans the rides you give it once |
| `scripts/destroy-k8s.sh` | Takes the cluster down in the right order |

The cluster bills by the hour, unlike Cloud Run (about 0.8 USD an hour idle, about 3.5 USD with all 8 api nodes): take it down when you
are done (about 15 minutes):
`cd /app/src/deployment && ./scripts/destroy-k8s.sh`. First time only: enable the Kubernetes Engine API.

### Scaling

The pod counts follow the load. A HorizontalPodAutoscaler (`k8s/base/autoscaling.yaml`) adds API pods when their CPU
passes 60% of what they request, since a route search keeps one CPU busy, and removes them after 5 quiet minutes.
When the 7 pods on the one api node are not enough, the new pods wait as Pending and the cluster autoscaler adds api
nodes (up to 8, `deploy_k8s/create_cluster.py`), which takes two or three minutes. A node empties and goes away once
the HPA scales back down. Before an event, raise the floor ahead of time instead of waiting for the load, then warm the
pods (`warm-api.sh` above).

```sh
# Watch the autoscalers, the pods and the nodes (each in its own terminal)
kubectl -n greenpath get hpa -w
kubectl -n greenpath get pods -l app=api-service -o wide -w
kubectl get nodes -l pool=api -w

# Load it: 40 routes at once through the Gateway. TOKEN is a Firebase ID token, the same one warm-api.sh takes as ID_TOKEN
for i in $(seq 40); do curl -s -o /dev/null -X POST "https://<host>/api/route/plan" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"origin":{"lat":42.3685,"lon":-71.0932},"destination":{"lat":42.3496,"lon":-71.0466},"region_id":"city_ma_boston_big"}' & done; wait

# Or scale by hand for a demo: move the HPA's floor (kubectl scale alone is undone by the HPA within seconds)
kubectl -n greenpath patch hpa api-service -p '{"spec":{"minReplicas":28}}'   # 4 api nodes
kubectl -n greenpath patch hpa api-service -p '{"spec":{"minReplicas":7}}'    # back to one node
```

### Continuous deployment

`.github/workflows/deploy-gke.yml` deploys every merge to `main` that touches the frontend, the API, RAG or `k8s/`.
It runs the API and RAG tests and the system test again on the merged code, then builds only the images whose
folder changed, tags them with the commit, pushes them to Artifact Registry and runs `scripts/ci-deploy-k8s.sh`.
That script reads the project's settings back from the running cluster, applies `k8s/gke` with the new images, waits
for every rollout and checks the app through the Gateway. The model image is not rebuilt (see above). Deploys run one
at a time, and one can be started by hand from the Actions tab (Run workflow, optionally rebuilding every image).

The workflow deploys onto a cluster that `deploy-k8s.sh` brought up; it does not create one. GitHub signs in to
Google Cloud with Workload Identity Federation, so no key is stored in GitHub. Set it up once, from a shell logged in to
the project (replace `PROJECT_ID`, `PROJECT_NUMBER` and `OWNER/REPO`):

```sh
gcloud iam service-accounts create github-deploy --project PROJECT_ID
for role in roles/artifactregistry.writer roles/container.developer; do
  gcloud projects add-iam-policy-binding PROJECT_ID --role "$role" \
    --member "serviceAccount:github-deploy@PROJECT_ID.iam.gserviceaccount.com"
done
gcloud iam workload-identity-pools create github --project PROJECT_ID --location global
gcloud iam workload-identity-pools providers create-oidc github --project PROJECT_ID --location global \
  --workload-identity-pool github --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition "assertion.repository == 'OWNER/REPO'"
gcloud iam service-accounts add-iam-policy-binding github-deploy@PROJECT_ID.iam.gserviceaccount.com \
  --project PROJECT_ID --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/OWNER/REPO"
```

Then add these repository variables (Settings, Secrets and variables, Actions, Variables). None of them is secret.

| Variable | Value |
|---|---|
| `GCP_PROJECT_ID` | the project ID |
| `GCP_REGION` | the Artifact Registry region, the same as `GCP_REGION` in `.env` |
| `GCP_WIF_PROVIDER` | `projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/github/providers/github` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `github-deploy@PROJECT_ID.iam.gserviceaccount.com` |
| `GKE_CLUSTER` | the cluster's name (`pulumi stack output cluster_name` in `deploy_k8s`) |
| `GKE_LOCATION` | its zone (`pulumi stack output cluster_location`) |

The deploy job runs in the GitHub environment `production`; add required reviewers there if a merge should wait for a
person before it reaches the cluster.
