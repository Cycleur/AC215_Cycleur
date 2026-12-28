# Cycleur

**Bike routes shaped by what you want to see.**

Harvard AC215 (MLOps & LLMOps), Fall 2026. Team Cycleur: Hongyu Yue, Xiaozao Wang, Liufei Zhu and Hailang Jiang.

**Video:** [presentation](https://youtu.be/yMy5aB163iE)

Tell Cycleur "quiet shady streets along the river" and it plans a ride that actually goes past trees and water, next to the shortest route so you can see what the detour costs. Once you pick a route, a ride advisor answers questions about it: weather at the time you ride, the climbs, sunset, traffic, or general cycling advice.

The scenery comes from a vision model we trained. It looks only at satellite tiles and predicts 15 scenery scores for every H3 cell (152 m across), such as tree canopy, water and historic character. Street-view photos were used only as training labels, so the model needs no street imagery when it runs, and Live mode can score a new area anywhere in the US on demand. On 620 cells our team rated by hand, its error is 16% lower than Gemini's when both see the same satellite image.

![Cycleur in a browser and on a phone: Shortest, Efficient and Best match routes over the scenery map, and the phone showing what Cycleur read from the request while it scores the places around the route](docs/figures/app.jpg)

Describe the ride you want, and Cycleur finds the route, on the web or on your phone.

## Contents

[How it works](#how-it-works) · [Repository structure](#repository-structure) · [Prerequisites and setup](#prerequisites-and-setup) · [Run locally](#run-locally) · [Usage and examples](#usage-and-examples) · [Deployment](#deployment) · [ML workflow and model gate](#ml-workflow-and-model-gate) · [Testing and CI/CD](#testing-and-cicd) · [Known issues and limitations](#known-issues-and-limitations) · [Milestones](#milestones) · [Team](#team)

## How it works

A ride starts with the shortest route over the OpenStreetMap road graph, so the rider sees something right away. Gemini then reads the request, and an optional reference photo, into a weight from −1 (less) to +1 (more) for each of the 15 scenery dimensions. The cells around the route get their scores, either from a precomputed file or live from the GPU model service. Each cell's 15 scores are multiplied by the weights and added up into one value: how well that cell fits this ride.

![From a sentence and a satellite image to one value per cell, then to routes](docs/figures/pipeline.jpg)

The API turns that value into road costs: a modified Dijkstra search treats a road as longer the worse it fits, and tries 25 sensitivity values, from the plain shortest route to large detours. To reach a great stretch a few ordinary blocks away, it also plans through "attractors", waypoints on the best-fitting 10% of nearby roads. From all candidates it keeps up to four routes that are genuinely different (Shortest, Efficient, Balanced, Best match) and streams progress to the map as it goes.

![Candidate routes, attractor waypoints and the routes picked](docs/figures/routing.jpg)

After a route is chosen, the advisor (Gemini with tools for weather, sunset, elevation, TomTom traffic, our cycling RAG and the rider's saved habits) answers questions about that specific ride, citing its sources. The rider can also ask for changes such as "more shade" and get a small and a bigger change beside the original.

More detail: [route search](src/api-service/ROUTING.md), [ride advisor](docs/agent.md), [data flow](docs/architecture/3-data-flow.png), [privacy, analytics and usage logs](docs/privacy-analytics.md).

## Repository structure

```text
src/
  frontend/         Next.js app (desktop and phone), proxies /api/* to the API
  api-service/      FastAPI: preference parsing, route search, advisor, accounts and saved rides
  model-service/    Satellite-tile inference (DINOv2 multitask model) and score fusion
  rag-service/      Cycling knowledge base: retrieval over ChromaDB
  data-collector/   NAIP aerial tiles, Mapillary street photos, OSM features per H3 cell
  data-labeler/     Gemini labels for aerial and street images
  data-processor/   Quality checks, spatial splits, training tables
  data-versioning/  DVC snapshots of the training data
  model-training/   Training on Vertex AI, fusion calibration and the launch gate
  workflow/         Vertex AI pipeline that chains the stages above
  region-builder/   Serving regions, imagery and precomputed scores
  routing-graph/    Road graphs and tiled state networks
  deployment/       Cloud Run CLI, Pulumi + Kubernetes for GKE, monitoring, ops console
tests/system/       End-to-end tests through the real frontend and API containers
docs/               Architecture, routing, advisor and testing write-ups, figures
```

Each component has its own README with its commands.

## Prerequisites and setup

To run it locally you need Docker with Compose v2. Nothing else is required for the test stack below. To work against the cloud you also need the `gcloud` CLI, logged in to our GCP project, and a service-account key in a `secrets/` folder next to the repository (not inside it). Containers mount that folder read-only and find the key through `GOOGLE_APPLICATION_CREDENTIALS`. Keys never go into an image or into git. Copy [`.env.example`](.env.example) to `.env` and fill in the project, bucket, Firebase and service URLs. Frontend work outside Docker needs Node 22, and Python components use [uv](https://docs.astral.sh/uv/).

## Run locally

The quickest way to see the app needs no keys at all:

```bash
docker compose -f docker-compose.ci.yml up --build --detach --wait
```

Open http://localhost:3000 for the website, http://localhost:3000/app for the app and http://localhost:9000/docs for the API. This is the real frontend and API with a bundled Boston road network, precomputed scores and a keyword parser standing in for Gemini. It is the same stack CI uses for system tests. For the full app (Gemini, sign-in, saved rides, the advisor's live tools), fill in `.env` and run `docker compose up --build api-service frontend`. The model service and RAG setup are in their own READMEs.

The website (home page, roadmap, FAQ, our story and terms) is plain HTML in [`src/frontend/public/site`](src/frontend/public/site); change it there. [`next.config.js`](src/frontend/next.config.js) gives each page its address. The app itself is [`src/frontend/src/app/app/page.jsx`](src/frontend/src/app/app/page.jsx).

## Usage and examples

Pick a start and an end on the map (search, tap, or use your location), add stops on the way, or skip the destination and ask for a loop of a given length. Then type what you are in the mood for:

| Try typing | What you get |
|---|---|
| `quiet shady streets` | Tree-lined residential detours next to the shortest route |
| `along the water, I don't mind going a bit longer` | Routes pulled toward the river, with a bigger detour allowed |
| `old brick buildings and cafes` | Historic and commercial streets weighted up |
| a photo of a place you like | Routes through streets that look like it |

Each route is colored from its weakest stretch to its best, and the match bar shows how much of it fits the request, so the trade-off against distance is easy to see. Any stretch can be previewed in 360° street view. Tap a route and ask the advisor "will it rain at 6?", "how steep is the climb?" or "how do I ride this safely with my kid?". Typing "more trees" afterwards refines the route instead.

![Six things to try: refine a route, plan from a photo, several stops, a loop with no destination, answers from cycling guides, and a ride briefing](docs/figures/features.jpg)

The API can be called directly. Against the local test stack, which accepts an unsigned emulator token:

```bash
TOKEN=$(python3 -c "import sys; sys.path.insert(0, 'tests/system'); from test_app import guest_token; print(guest_token())")
curl -s http://localhost:9000/route -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"origin": {"lat": 42.3685, "lon": -71.0932}, "destination": {"lat": 42.3636, "lon": -71.1050},
       "text": "quiet shady streets", "region_id": "city_ma_boston_big"}'
```

The response lists each route (`kind`, `distance_m`, `detour`, `match`, GeoJSON geometry) and the weights it read from the text. The app itself uses `POST /route/stream`, which sends the same result as a stream of progress events.

## Deployment

![Technical architecture](docs/architecture/1-technical-architecture.png)

The app runs in two places, built from the same images.

**GKE** is the main deployment. Pulumi creates the network, cluster, node pools and Workload Identity. Plain Kubernetes manifests in [`src/deployment/k8s`](src/deployment/k8s) run the frontend, API, model service, RAG and Chroma behind one HTTPS Gateway. From the deployment container (`cd src/deployment && bash docker-shell.sh`):

```bash
(cd deploy_base && pulumi up --stack dev)     # static IP and certificate
(cd deploy_images && pulumi up --stack dev)   # build images, pin digests
(cd deploy_k8s && pulumi up --stack dev)      # network, cluster, node pools
bash scripts/deploy-k8s.sh                    # apply workloads, print the HTTPS address
```

After the first setup, a merge to `main` deploys by itself: [`deploy-gke.yml`](.github/workflows/deploy-gke.yml) reruns the API, RAG and system tests on the merged code, builds only the images that changed, rolls them out and smoke-tests the Gateway. GitHub signs in to GCP through Workload Identity Federation, so there is no key file.

**Scaling.** The API runs 7 to 56 copies under a HorizontalPodAutoscaler (60% CPU target), and its node pool grows from 1 to 8 nodes with it. Each copy plans one route at a time, so the count follows the number of riders and drops back after five quiet minutes. The frontend and RAG scale between 2 and 4 copies. To watch it, or to move it by hand for a demo (a plain `kubectl scale` is undone by the HPA within seconds):

```bash
kubectl -n greenpath get hpa,pods -w                                         # replicas follow load
kubectl -n greenpath patch hpa api-service -p '{"spec":{"minReplicas":28}}'  # scale up to 4 nodes
kubectl -n greenpath patch hpa api-service -p '{"spec":{"minReplicas":7}}'   # and back down
```

A load loop for the demo is in the [deployment guide](src/deployment/README.md).

**Cloud Run** runs the same app with the model service on L4 GPUs (up to six, scaling to zero), and is where Live mode scores new areas on demand. It is deployed service by service with `python cli.py --deploy --service model|api|frontend`, and every deploy is followed by a check that the live model matches training (below).

**Precomputed vs Live.** Precomputed mode reads scores computed ahead of time. Live mode scores the cells around each ride on the spot, so a newly trained model is in use the same day, with no rescoring of the whole country. Loop rides, end to end:

| Loop | Precomputed | Live |
|---|---|---|
| 23 km | 6 s | 17 s |
| 41 km | 7 s | 24 s |
| 84 km | 23 s | 68 s |

Monitoring is a Cloud Monitoring dashboard with alerts for the frontend going down and for route or advisor failures. There is also a small read-only console (`bash src/deployment/console/console.sh`, http://localhost:8095) showing users, request timing and the GKE cluster. Full setup, IAM and teardown are in the [deployment guide](src/deployment/README.md).

## ML workflow and model gate

The Vertex AI pipeline in [`src/workflow`](src/workflow) chains collect → label → prepare → train. One command runs it all: `python cli.py --pipeline`. Training data is versioned with DVC, and runs are logged to W&B.

**Data.** The dataset covers 79 areas in 26 states: 54,062 cells and 1,154,608 labels. Each cell pairs a NAIP tile with OSM features and two to four nearby Mapillary photos, picked by Maximal Marginal Relevance to face different directions. Gemini labels the aerial tile and the photos separately, and the data is split by H3 blocks so nearby cells never leak across splits.

![Dataset: 79 study areas, street photos picked per cell, and Gemini labels for both views](docs/figures/dataset.jpg)

**Model.** A DINOv2-S backbone, frozen except its last two blocks, feeds two small heads: one learns the 15 street labels, the other the 14 aerial labels. It is fine-tuned on a Vertex CustomJob. At serving time only the satellite tile goes in, and the two heads are mixed per dimension, `F = w·S + (1−w)·A + c`, leaning on the head that reads that dimension better. Water access comes from the aerial head alone (w = 0), architecture mostly from the street head (w = 0.7).

![Two heads on one backbone. Faded: training, where each head learns its own labels. In between: at serving time the two heads' scores are mixed per dimension into one score](docs/figures/model.jpg)

**Results.** On 620 cells our team rated by hand, given the same satellite image:

| | MAE (lower is better) | Spearman (higher is better) |
|---|---|---|
| Gemini, satellite image only | 0.137 | 0.50 |
| **Ours** | **0.115** | **0.55** |

The street labels used in training carry what a satellite image alone can't show.

Retraining is started by hand with the same `python cli.py --pipeline` command, usually after new areas are collected; there is no automatic trigger.

A new model has to pass two checks before riders see it:

| Check | Metric | Threshold | Last result |
|---|---|---|---|
| Launch gate, against human ratings | overall MAE vs the model in production | not worse by more than 0.005 | −0.0037, i.e. better (CV estimate) |
| | tree_canopy accuracy, or architectural / historic / commercial ranking (Spearman) | at least one of them better | overall Spearman +0.012 (CV estimate) |
| Deploy check, after every model rollout | 50 validation cells scored by the live service vs training-time predictions | max difference ≤ 0.01 | passes |

The launch gate is evaluated with 5-fold spatial cross-validation on 620 human-rated cells, and once on a held-out set of 140 cells ([details](src/model-training/fusion/README.md)). The deploy check is in [`src/deployment/cli.py`](src/deployment/cli.py). A model that fails it is not switched in.

## Testing and CI/CD

Every push and pull request runs lint (ruff, YAML, large files, private keys) and the tests of whatever changed, each component in its own workflow under [`.github/workflows`](.github/workflows). Every pull request also starts the whole app in Docker and runs the system tests against it: route streams, stops, loops and sign-in. Merging to `main` builds the changed images and rolls them out to GKE.

| Service | Line coverage | Gate |
|---|---|---|
| api-service | 96% | 70% |
| model-service | 99% | 70% |
| rag-service | 87% | 70% |

The data pipeline, deployment, region-builder and routing-graph components have their own tests without a coverage gate. The frontend has Node tests but no coverage measurement. What CI does not cover (live Gemini, GPU inference, browser sign-in) and how each of those is checked instead is listed in [docs/testing.md](docs/testing.md#6-not-covered-by-ci).

## Known issues and limitations

GKE has no GPU quota, so its model pod runs on CPU and the GKE app serves precomputed scores only. Live scoring of new areas runs on Cloud Run. Scenery is read from overhead imagery, so things only visible from the street, or changes since the NAIP photo was taken, can be missed. "Scenic" is subjective, and the scores reflect our raters. Very long rides are bounded by detour and memory limits, and sparse road networks may give fewer than four distinct routes. Where too few cells have scores, the app falls back to the shortest route. Elevation comes from AWS Terrain Tiles (with USGS as a fallback), and traffic only covers what TomTom reports.

Next we would like turn-by-turn navigation and precomputed scores for the whole US, so no ride waits on GPU inference.

## Milestones

| Milestone | Where |
|---|---|
| MS5 Deployment and final delivery | this README |
| MS4 Design and development | [`milestone4` branch](../../tree/milestone4) |
| MS3 Integration and deployment | [`milestone3` branch](../../tree/milestone3) |
| MS2 MLOps infrastructure | [`milestone2` branch](../../tree/milestone2) |

## Team

| Member | Responsibilities |
|---|---|
| Hongyu Yue | System architecture, ML infra & MLOps, CI/CD, model training, data engineering, frontend |
| Xiaozao Wang | Model training, agent building, routing algorithms |
| Liufei Zhu | Model training, backend services, service monitoring, frontend |
| Hailang Jiang | RAG tool, assistant's language style |
