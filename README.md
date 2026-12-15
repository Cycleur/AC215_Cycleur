# Cycleur

**Bike routes shaped by your preferences.**

Cycleur helps riders find a route that feels right: shady streets, river views, quiet neighborhoods, or places that look like a favorite photo. Set your ride's points, describe what you want, and compare routes that balance distance with scenery. Choose a route, then ask the ride advisor about weather, hills, sunset, or conditions along the way.

## Contents

- [Demo](#demo)
- [Features](#features)
- [How it works](#how-it-works)
- [Repository structure](#repository-structure)
- [Architecture](#architecture)
- [Vertex AI pipeline](#vertex-ai-pipeline)
- [Routing and ride advisor](#routing-and-ride-advisor)
- [Run locally](#run-locally)
- [Deployment and monitoring](#deployment-and-monitoring)
- [Testing and CI](#testing-and-ci)
- [Limitations](#limitations)
- [Next steps](#next-steps)

## Demo

### Route planning

https://github.com/user-attachments/assets/ac976e33-7149-4a62-8abd-53dfe4bad22e

### Ride advisor

https://github.com/user-attachments/assets/4f315b55-c4b4-4790-bc1a-176a918e8a17

### Home screen

https://github.com/user-attachments/assets/7b7409ea-1357-40cf-9f1f-0f9861737458

<details>
<summary>Application screenshots</summary>

**Route comparison**

![Cycleur route comparison in the dark theme](docs/frontend/routes-dark.webp)

**Ride advisor**

![Cycleur ride advisor in the light theme](docs/frontend/advisor-light.webp)

</details>

## Features

- **Describe the ride.** Enter a preference in your own words or supply a reference photo. Gemini translates the request into scenery preferences.
- **Compare routes.** View the shortest route alongside Efficient, Balanced, and Best match options, with distance and preference match shown together.
- **Plan stops and round trips.** Search for places, tap the map, or use your location. Reorder stops, return to the start, or request a loop of a chosen length.
- **Refine a route.** Follow up with changes such as more shade or more water views, and compare the resulting route versions.
- **Ask the ride advisor.** Check weather, sunset, elevation, live motor traffic, and cycling knowledge for the selected route.
- **Explore the surroundings.** Inspect scenery heatmaps, route highlights, street photos, and 360-degree panoramas where imagery is available.
- **Keep rides and preferences.** Sign in with Google, email/password, or a guest account. Save rides and conversations; explicitly choose whether to remember riding habits.
- **Use desktop or mobile.** Touch controls, mobile sheets, light and dark themes, and an interactive first-ride tutorial support both interfaces.

## How it works

1. **Set the ride.** Cycleur loads the relevant OpenStreetMap road network and finds the shortest route before a scenery preference is needed.
2. **Read the request.** Gemini converts text and an optional reference photo into weights across 15 scenery dimensions, such as tree canopy, water access, and architectural character.
3. **Score the surroundings.** A fine-tuned vision model predicts scenery from aerial tiles. Scores are read from a precomputed dataset or requested live from Model Service.
4. **Search for alternatives.** The API converts scenery match into road costs, searches within detour limits, and selects distinct routes with useful distance/match tradeoffs. Progress streams to the map.
5. **Discuss the chosen route.** The advisor combines route context with tool results and retrieved cycling documents. Follow-up requests can refine the route or ask for advice.

The vision model supplies scenery estimates. Gemini interprets requests and writes advisor responses. Route geometry comes from graph search over roads.

## Repository structure

```text
.
├── .env.example                 # Environment variable template
├── .gitattributes               # Git file handling and shell-script line endings
├── .github/
│   └── workflows/               # Component CI and system-test workflows
├── .gitignore                   # Credentials, caches, and generated-file exclusions
├── .pre-commit-config.yaml      # Lint, YAML, large-file, and private-key checks
├── README.md
├── docker-compose.yml           # Cloud-connected local development
├── docker-compose.ci.yml         # Credential-free system-test stack
├── ruff.toml                    # Shared Python lint rules
├── docs/                        # Architecture, routing, advisor, and testing guides
├── tests/
│   └── system/                  # HTTP tests through the frontend and API
├── tools/                       # Area exploration and visual-asset utilities
└── src/
    ├── frontend/                # Next.js interface and API proxies
    ├── api-service/             # Route planning, advisor, accounts, and saved rides
    ├── model-service/           # Aerial-image inference and score fusion
    ├── rag-service/             # Cycling knowledge retrieval and Chroma integration
    ├── data-collector/          # Aerial tiles, street photos, and map features
    ├── data-labeler/            # Image labeling with Gemini
    ├── data-processor/          # Quality checks, splits, and training tables
    ├── data-versioning/         # DVC snapshots of training data
    ├── model-training/          # DINOv2 training and fusion experiments
    ├── region-builder/          # Serving regions, imagery, and precomputed scores
    ├── routing-graph/           # Road graphs and tiled state networks
    ├── workflow/                # Vertex AI pipeline orchestration
    └── deployment/              # Cloud Run, Pulumi, GKE, and monitoring
```

| Component | Main tools | Starting point |
|---|---|---|
| Web interface | Next.js, React, Leaflet, MapLibre, Firebase | [`src/frontend`](src/frontend) |
| Application API | FastAPI, NumPy, SciPy, H3, Gemini | [Route planning guide](src/api-service/ROUTING.md) |
| Vision inference | PyTorch, timm, DINOv2 | [Model Service](src/model-service/README.md) |
| Knowledge retrieval | ChromaDB, Gemini embeddings | [RAG service](src/rag-service/README.md) |
| Data preparation | pandas, Parquet, H3, Cloud Storage | [Data processor](src/data-processor/README.md) |
| Training and versioning | PyTorch, Vertex AI, W&B, DVC | [Training](src/model-training/README.md) · [Data versioning](src/data-versioning/README.md) |
| Serving data | OpenStreetMap, NAIP, H3 | [Region builder](src/region-builder/README.md) · [Road networks](src/routing-graph/README.md) |
| Infrastructure | Docker, Cloud Run, GKE, Pulumi | [Deployment guide](src/deployment/README.md) |

## Architecture

### Solution architecture

The main workflows cover collection and labeling, training, deployment, ride planning, and route advice. Cloud Storage holds datasets and model artifacts; Firestore holds rider data and saved rides.

![Cycleur solution architecture](docs/architecture/2-solution-architecture.png)

### Technical architecture

The frontend calls the application API, which coordinates routing, inference, and advisor tools. The knowledge service retrieves evidence from ChromaDB. The application components have Cloud Run and GKE deployment configurations.

![Cycleur technical architecture](docs/architecture/1-technical-architecture.png)

### Data flow

Street photos, aerial imagery, and map data become training labels, model artifacts, serving regions, and route scores. Precomputed and live scoring paths share a model-version contract.

![Cycleur data flow](docs/architecture/3-data-flow.png)

<details>
<summary>Sequence: plan a ride</summary>

The shortest route is prepared first. Preference parsing and score retrieval feed route search, and the response streams progress and results to the interface.

![Ride planning sequence](docs/architecture/4-sequence-plan-ride.png)

</details>

<details>
<summary>Sequence: ask the advisor</summary>

The API records the turn, runs requested tools, checks generated recommendations against tool facts where applicable, and saves the answer.

![Ride advisor sequence](docs/architecture/5-sequence-ask-advisor.png)

</details>

## Vertex AI pipeline

The Vertex AI workflow runs collection, labeling, data preparation, and model training. Container components handle the data stages; a Vertex AI CustomJob runs the PyTorch trainer.

### Pipeline stages

| Stage | Work performed | Component |
|---|---|---|
| Collect | Associate H3 cells with NAIP aerial tiles, Mapillary street photos, and OpenStreetMap features | `data-collector` |
| Label | Use Gemini to rate aerial and street imagery across scenery dimensions | `data-labeler` |
| Prepare | Flag unusable examples, apply manual review, assign spatial splits, and assemble labeled tables | `data-processor` |
| Train | Fine-tune DINOv2 and task heads; save checkpoints, configuration, predictions, and validation metrics | `model-training` |

Validation cells are split by H3 blocks, and designated test areas are held out as groups to reduce leakage from nearby images. Training excludes test rows and masks missing labels rather than treating them as zero.

### Run the pipeline

Configure cloud access using [`.env.example`](.env.example), then select the collection areas and datasets in [`src/workflow/cli.py`](src/workflow/cli.py). Point training at the dataset produced by preparation. The workflow uses published component images, an uploaded trainer package, and a service account with access to Vertex AI, Cloud Storage, and the required secrets.

Open the workflow container from the repository root:

```bash
(cd src/workflow && bash docker-shell.sh)
```

| Task | Command inside the workflow container |
|---|---|
| Collect, label, and prepare data | `python cli.py --data_pipeline` |
| CPU smoke training: 96 train cells, 48 validation cells, two epochs | `DRY_RUN=true python cli.py --model_training` |
| Full GPU training | `DRY_RUN=false python cli.py --model_training --accelerator l4` (or `t4`) |
| All four stages, with matching dataset settings and prepared WebP tiles | `python cli.py --pipeline` |
| Rerun one data stage | `python cli.py --data_collector`, `--data_labeler`, or `--data_processor` |

Training expects WebP tiles prepared by region-builder's `webp-training` command. The full workflow does not create that cache: for a new dataset, run the data pipeline, prepare WebP tiles, then train. GPU runs require quota for the selected accelerator. Pipeline caching is disabled; training artifacts and validation metrics are written to Cloud Storage, with optional W&B logging.

| Supporting task | Entry point |
|---|---|
| Publish data-stage images | `bash docker-build-push.sh` in each of `src/data-collector`, `src/data-labeler`, and `src/data-processor` |
| Upload updated trainer code | `sh package-trainer.sh` in `src/model-training` |
| Prepare training WebP tiles | `bash cloud-run.sh webp-training <training-id>` in `src/region-builder` ([setup](src/region-builder/README.md#on-cloud-run-large-regions)) |
| Snapshot or restore training data | [DVC versioning guide](src/data-versioning/README.md) |
| Build serving regions and precompute scores | [Region builder](src/region-builder/README.md) and [road networks](src/routing-graph/README.md) |

### Vision model

The selected architecture is **DINOv2-S with two MLP heads**, fine-tuning the last two encoder blocks and normalization layers. A 256 × 256 aerial tile is resized to 224 × 224 for the model, which predicts:

- **15 street-view targets**, representing the street-level view.
- **14 aerial targets**, representing the overhead view; `visual_clutter` has no aerial target.

Both heads see the same aerial image at inference. Their outputs are combined into 15 scenery scores using per-dimension weights and calibration offsets:

```text
score = clip(w × street + (1 − w) × aerial + c, 0, 1)
```

For `visual_clutter`, fusion uses only the street head plus its offset. Inference does not require a street photo. Training and serving share the network definition and preprocessing.

The [model manifest](src/api-service/data/baselines/manifest.json) pins the training dataset and model run used by the API. Deployment checks model identity, score compatibility, and reference predictions before accepting a rollout.

Training records validation MAE and tolerance accuracy for each head, with missing labels masked. Human-rating calibration and fusion experiments are in [`src/model-training/fusion`](src/model-training/fusion).

## Routing and ride advisor

### Route search

The API snaps ride points to the road graph, prepares a bounded search area, and assigns road costs from distance and scenery mismatch. It searches multiple sensitivities and routes through promising scenery, then compares candidate length, match, and overlap.

The interface shows **Shortest**, **Efficient**, **Balanced**, and **Best match** when enough distinct routes exist. A longer option must offer a useful tradeoff; a constrained network can return fewer alternatives. Loops and rides through stops use the same preference scores with additional search logic.

Scenery scores use a fixed reference distribution from the model's predictions, so later batches do not change the scale used for earlier cells. Refinement reuses the ride's cached scores where available and records a new route version.

| Score source | How it works | Where it is offered |
|---|---|---|
| Precomputed | Read region/network score files produced ahead of time for a particular model | Cloud Run and GKE |
| Live | Request scores for the ride's cells from Model Service and stream batches to the map | Cloud Run with live scoring enabled |

Details: [Route planning](src/api-service/ROUTING.md) · [Search interface](docs/routing/search-interface.md) · [Network storage](docs/routing/network.md) · [Regression checks](docs/routing/regression.md).

### Ride advisor

Once a route is selected, Gemini can request tools using its geometry, street attributes, scenery, and conversation context.

| Tool | Information supplied |
|---|---|
| Weather | Temperature, wind, rain, and conditions during the ride, from Open-Meteo |
| Sunset | Sunrise, sunset, dusk, and golden-hour times; optional sunset-quality forecasts from Sunsethue |
| Elevation | Climb, descent, and steep stretches, using USGS terrain tiles |
| Traffic | Current motor-traffic conditions, incidents, and closures from TomTom |
| Cycling knowledge | Retrieved passages and source links from the RAG service and ChromaDB |
| Memory | Rider-approved habits, such as usual speed or preferences about hills |

The interface shows tool progress. Missing sources are reported, and ride recommendations include checks on numerical claims against tool results. Habits are saved only after the rider accepts the memory card.

Implementation: [`api/advisor`](src/api-service/api/advisor). Background and configuration: [Ride advisor guide](docs/agent.md) and [RAG service guide](src/rag-service/README.md).

## Run locally

Use Docker with Compose v2. Commands below run from the repository root; on Windows, use Git Bash for shell examples. Cloud-connected operation also needs access to the configured Google Cloud project, data bucket, and Firebase project.

### Credential-free test stack

```bash
docker compose -f docker-compose.ci.yml up --build --detach --wait
```

Frontend: **http://localhost:3000**. API documentation: **http://localhost:9000/docs**.

This starts the real frontend and API with a bundled Boston road network, precomputed test scores, a keyword preference parser, and emulator-mode token verification. Automated system tests supply their own synthetic sign-in token. Full interactive sign-in, saved rides, and live advisor tools need the cloud-connected setup.

### Cloud-connected development

Copy [`.env.example`](.env.example) to `.env` and set the project, bucket, Firebase configuration, and service URLs for your environment:

```bash
cp .env.example .env
docker compose up --build api-service frontend
```

Compose mounts credentials read-only from `../secrets`. Configure access to the data bucket, Firebase, and the model and knowledge services using [`.env.example`](.env.example). Model Service runs separately; see its [setup guide](src/model-service/README.md) for local inference or private endpoint access.

For local knowledge retrieval, also start the RAG API and Chroma:

```bash
docker compose up --build rag-api chromadb
```

Load or restore the knowledge index before retrieval is ready. The [RAG guide](src/rag-service/README.md) covers index preparation and cloud access. The [Model Service guide](src/model-service/README.md) covers model artifacts, local inference, and private endpoint access.

## Deployment and monitoring

Deploy the application to Cloud Run for GPU-backed live scoring or to GKE for a shared HTTPS entry point and precomputed scores.

| | Cloud Run | GKE |
|---|---|---|
| Application services | Separate services, with IAM for private service calls | Kubernetes workloads behind a shared HTTPS Gateway |
| Model inference | L4 GPU configuration, up to six instances | One CPU model pod |
| Scores in the interface | Precomputed and live | Precomputed; `LIVE_SCORES=off` |
| Infrastructure | Deployment CLI; RAG managed separately | Pulumi stacks, Kubernetes manifests, and deployment scripts |
| Capacity | Request-driven scaling; Model Service can scale to zero | Provisioned node pools and configured replicas |

### Deployment workflow

Set the project, bucket, and Firebase settings in `.env`, and authenticate with gcloud. The deployment container includes gcloud, Pulumi, kubectl, and Docker; it uses the host's Google Cloud login. On Windows, set `GCLOUD_CONFIG_DIR` to the native host gcloud configuration path.

Open it from the repository root:

```bash
(cd src/deployment && bash docker-shell.sh)
```

| Step | Command | Run from |
|---|---|---|
| Prepare the selected checkpoint and network code | `python cli.py --prepare` | Deployment container, `/app/src/deployment` |
| Publish the model image | `bash docker-build-push.sh` | Host, `src/model-service` |
| Publish API or frontend images for Cloud Run | `bash docker-build-push.sh` | Host, `src/api-service` or `src/frontend` |

Select the desired `TRAINING_ID` and `RUN_ID` in [`src/deployment/cli.py`](src/deployment/cli.py) before preparing the model. The same model image supports GPU inference on Cloud Run and CPU inference on GKE. First-time IAM, registry, API, and quota setup is covered in the [deployment guide](src/deployment/README.md).

### Deploy to Cloud Run

The frontend is public; private services use IAM-authenticated calls. Model Service uses an L4 GPU for live scoring. The API and frontend run on CPUs; Gemini inference runs through Vertex AI.

| Service | Image source | Compute and memory | Access |
|---|---|---|---|
| Frontend | `src/frontend/Dockerfile` | **CPU:** 1 vCPU, 512 MiB | Public |
| Application API | `src/api-service/Dockerfile` | **CPU:** 2 vCPU, 8 GiB | Frontend service account |
| Model Service | `src/model-service/Dockerfile` | **GPU:** 1 NVIDIA L4, 8 vCPU, 32 GiB per instance | API service account |
| RAG API | `src/rag-service/Dockerfile`, target `rag` | **CPU:** resources configured in the separate RAG deployment | Private |
| Chroma database | `src/rag-service/Dockerfile`, target `chroma` | **CPU:** resources configured in the separate RAG deployment | Internal to the RAG runtime |

Model Service runs in `us-east4` with up to six GPU instances. The API and frontend use `GOOGLE_CLOUD_LOCATION` (default `us-central1`), with maximums of one and three instances respectively. Application resource settings are defined in the deployment CLI's `SERVICES` table.

After publishing images, deploy in dependency order inside the deployment container:

| Order | Deploy | Validate |
|---|---|---|
| 1. Model | `python cli.py --deploy --service model` | `python cli.py --test --service model` |
| 2. API | `python cli.py --deploy --service api` | `python cli.py --test --service api --full` |
| 3. Frontend | `python cli.py --deploy --service frontend` | `python cli.py --test --service frontend` |

The CLI resolves upstream service URLs and checks model identity, reference data, and inference capacity. The API's `--full` validation plans a real ride. Deploy the RAG runtime separately using its [build and restoration instructions](src/rag-service/README.md#buildupload-and-chroma-restoration); API deployment expects `greenpath-rag-service` in the configured project and region.

### Deploy to GKE

GKE runs the same application images behind one HTTPS Gateway. Private nodes use Cloud NAT, and Kubernetes service accounts use Workload Identity. Precomputed scores are served by default; live scoring is hidden because the model pod runs on CPU.

Apply the Pulumi stacks in order inside the deployment container, using a stack configured for the project in `.env`:

| Order | Purpose | Directory | Command |
|---|---|---|---|
| 1 | Static IP and HTTPS certificate | `/app/src/deployment/deploy_base` | `pulumi up --stack dev` |
| 2 | Build images and pin their digests | `/app/src/deployment/deploy_images` | `pulumi up --stack dev` |
| 3 | Network, cluster, node pools, and identities | `/app/src/deployment/deploy_k8s` | `pulumi up --stack dev` |
| 4 | Apply workloads and print the HTTPS address | `/app/src/deployment` | `bash scripts/deploy-k8s.sh` |
| 5 | Inspect running pods | `/app/src/deployment` | `kubectl -n greenpath get pods -o wide` |

Publish the prepared model image before applying `deploy_images`. For application updates, rerun the image stack and workload deploy script; apply the cluster stack when infrastructure changes. [GKE setup and operations](src/deployment/README.md#kubernetes-on-gke) covers stack initialization, warm-up, and shutdown.

Firebase Authentication supports Google, email/password, and guest sign-in. The API verifies tokens and stores rides, route versions, conversations, and approved memories in Firestore. A guest can link an account and keep their rides; the API is the only application component that reads and writes Firestore.

### Observability

Services emit structured JSON logs with request IDs and latency measurements. A shared request ID connects API, model, and RAG events. Model logs separate tile download, decode, and inference time; training records model metrics with optional W&B logging.

Cloud Run monitoring covers frontend uptime, request failures, Gemini fallbacks, missing imagery, advisor source failures, and recent warnings/errors. Dashboard and alert definitions are in [`src/deployment/monitoring`](src/deployment/monitoring).

| Operation | Command | Run from |
|---|---|---|
| Apply Cloud Run dashboards, metrics, and alerts | `bash scripts/monitoring.sh` | Deployment container, `/app/src/deployment` |
| Open the read-only operations console | `bash console/console.sh` | Host, `src/deployment` |

The console at **http://localhost:8095** shows users, request timing, and GKE cluster status. It binds to localhost and uses the deployment image.

<details>
<summary>Monitoring architecture</summary>

![Monitoring architecture](docs/architecture/6-monitoring-architecture.png)

</details>

## Testing and CI

GitHub Actions runs component tests, coverage checks, linting, and image builds on relevant changes. Image builds validate packaging without pushing or deploying; release commands are shown above.

| Area | Checks |
|---|---|
| Repository | Ruff, YAML checks, large-file checks, and private-key detection through pre-commit |
| API, Model Service, RAG | Python tests and coverage, with a 70% coverage gate in service workflows; Docker image builds |
| Frontend | ESLint, Node tests, and the production image build, including `next build` |
| Data and infrastructure | Tests for preparation, deployment, region building, and routing graphs; component image builds |
| System | HTTP tests through the real frontend and API containers, covering route streams, stops, loops, and authentication |

The [testing guide](docs/testing.md) describes suites, CI configuration, coverage reporting, and commands. See [`.github/workflows`](.github/workflows) for enforced checks and [`tests/system`](tests/system) for the credential-free application tests.

## Limitations

- **No GPUs on GKE.** The Kubernetes deployment currently runs Model Service on a single CPU pod and offers precomputed scores only. GPU-backed live scoring is available through Cloud Run. Cloud Run GPU capacity does not provide GPU capacity to the GKE cluster.
- **Incomplete geographic coverage.** Preference-based routing depends on prepared road networks, usable aerial imagery, and model scores. Nationwide coverage is not yet available. Where too few cells have scores, the API returns the shortest route without scenery-based alternatives.
- **Scenery is estimated from aerial imagery.** Street-view labels help train the model, but inference sees only the overhead image. Street-level details can be obscured, imagery may be dated, and subjective qualities such as scenic appeal may differ from the rider's experience.
- **Large searches are bounded.** Detour, graph-size, and memory limits constrain the search area. Very large rides can be rejected, and sparse or disconnected road networks may yield fewer distinct route options.

## Next steps

1. **Turn-by-turn navigation.** Add spoken directions and live progress along the selected route so riders can follow it while cycling.
2. **Precomputed coverage across the United States.** Expand imagery preparation and score every supported cell ahead of time, making scenery-aware routes available across the country without waiting for GPU inference on each ride.
