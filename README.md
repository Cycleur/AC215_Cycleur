# Cycleur · Milestone 4

Cycleur plans bike rides that feel the way the rider wants. Tap a start and a destination, then describe the ride. Our
fine-tuned model scores the aerial image of every cell along the way, and the app proposes three routes. Then ask the
advisor about the route you chose. (GreenPath is the project's earlier name; service and image names still use it.)

**Contents:** [Demo](#demo) · [Architecture](#architecture) · [1. Ride advisor and RAG](#1-ride-advisor-and-rag) ·
[2. Kubernetes deployment](#2-kubernetes-deployment) ·
[3. Precomputed and live, Cloud Run and GKE](#3-precomputed-and-live-cloud-run-and-gke) ·
[4. Frontend](#4-frontend) · [5. CI/CD and tests](#5-cicd-and-tests) · [6. Monitoring](#6-monitoring) ·
[7. Sign-in and saved rides](#7-sign-in-and-saved-rides) · [8. Next steps](#8-next-steps)

## Demo

### Routing, scored live

<!-- Replace the next line with routing.mp4: open README.md in GitHub's editor and drag the file onto it. -->
https://github.com/user-attachments/assets/ac976e33-7149-4a62-8abd-53dfe4bad22e



The ride goes from Harvard University to Wellesley College, described as "a relaxed ride along the river with lots of
trees and shade…". The search is set to **Wide · Live · Extra**: every cell is scored live, with all six GPUs warmed up.
The demo uses Live because it shows the model at work. With the default, Precomputed, the heat map appears almost at
once. Why there are both: [Why two of each](#why-two-of-each).
- The shortest route appears at once, as a dashed line.
- The Model Service then scores every aerial cell around it. The heat map fills in batch by batch: orange matches the
  wish, blue does not.
- Last come three routes plus the shortest.

How the routes are found: [src/api-service/ROUTING.md](src/api-service/ROUTING.md).

### The ride advisor (agent)

<!-- Replace the next line with agent.mp4: open README.md in GitHub's editor and drag the file onto it. -->
https://github.com/user-attachments/assets/4f315b55-c4b4-4790-bc1a-176a918e8a17



The best-match route is locked, then the rider asks: "I'd like to ride this route tomorrow. Could you tell me when would
be a good time to set off?" The advisor checks the weather, the sunset and the hills, and each step shows as it
happens. It answers with one recommendation for each.

## Architecture

The app runs on **Cloud Run** today, but diagrams 1 and 2 draw its **Kubernetes (GKE)** deployment, built from the
same images. Diagram 1 also shows Cloud Run, in the box "Cloud Run · live today". Why there are two versions:
[Why two of each](#why-two-of-each).

The sources of the five diagrams (SVG) are next to them in [docs/architecture/](docs/architecture/); the monitoring
diagram is in [section 6](#6-monitoring).

**1. Technical architecture.** Where every part runs and how the parts talk to each other (protocol and port):
- the Vertex AI pipeline that collects and labels the data and trains the model;
- Artifact Registry and Cloud Storage;
- the GKE cluster: Gateway → frontend → api-service → rag-service and vector-db, plus four model-service pods;
- Cloud Run, with the Model Service on L4 GPUs;
- Gemini, Firebase, and the outside APIs.

![Technical architecture](docs/architecture/1-technical-architecture.png)

**2. Solution architecture.** Who does what:
- five processes: collect and label data, train the model, build and deploy, plan a ride, ask about a route;
- the parts that carry them out;
- the state each one leaves behind: code, images, data and models, dataset versions, regions, the knowledge index,
  accounts and rides, infrastructure.

![Solution architecture](docs/architecture/2-solution-architecture.png)

**3. Data flow.** From street photos, aerial tiles and OpenStreetMap to a colour on the heat map: each step, where its
output is kept and how it is versioned. At the bottom:
- the two ways a score reaches the map: precomputed, or live from the Model Service;
- the version guard that makes both come from the same model.

![Data flow](docs/architecture/3-data-flow.png)

**4. Sequence: plan a ride.** One ride request, numbered in order:
1. The shortest route comes back first.
2. Gemini reads the wish while the scores come from the precomputed file or from the Model Service.
3. The route search runs, and the three routes stream back as NDJSON.

The orange box shows what the rider sees when the Model Service is down or too slow.

![Sequence: plan a ride](docs/architecture/4-sequence-plan-ride.png)

**5. Sequence: ask the advisor.** One advisor turn:
1. The question and a lease are saved.
2. Gemini picks tools, and they run at the same time.
3. Gemini writes the answer, with its numbers checked against the tools' facts.
4. The answer is saved, then sent.

The orange box: when the weather API is down, the turn still answers.

![Sequence: ask the advisor](docs/architecture/5-sequence-ask-advisor.png)

### Code organization

Each folder in `src/` is one component with its own Dockerfile, `docker-shell.sh` and README.

| Folder | Part | What it does |
|---|---|---|
| `src/frontend/` | App | Next.js web app (PWA): map, heat map, route options, advisor chat, sign-in, saved rides |
| `src/api-service/` | App | FastAPI backend: reads the wish with Gemini, scores and searches routes, runs the advisor agent, stores rides in Firestore |
| `src/model-service/` | App | Scores H3 cells from their aerial tiles (DINOv2-S, 15 scores each); runs on an L4 GPU on Cloud Run, or on CPU on GKE |
| `src/rag-service/` | App | Cycling knowledge: Chroma index of 398 passages, searched by the advisor |
| `src/data-collector/` | ML pipeline | Turns map boxes into a dataset: a NAIP aerial tile and OSM / WorldCover features per cell, plus Mapillary street photos in cities |
| `src/data-labeler/` | ML pipeline | Gemini labels each aerial tile and street photo on 16 dimensions |
| `src/data-processor/` | ML pipeline | Splits, calibrates and fuses the labels into the training table (15 targets) |
| `src/model-training/` | ML pipeline | Trains DINOv2-S with a linear head on Vertex AI, logged to W&B |
| `src/workflow/` | ML pipeline | Chains collect, label, process and train into one Vertex AI pipeline |
| `src/data-versioning/` | ML pipeline | Snapshots a training set (table and tiles) with DVC |
| `src/region-builder/` | Serving data | Builds a serving region from a box: road graph, aerial tiles, precomputed scores; large regions run as Cloud Run jobs |
| `src/routing-graph/` | Serving data | Builds the bike road graph from OpenStreetMap; used by region-builder |
| `src/deployment/` | Operations | Cloud Run deploy tool (`cli.py`), Pulumi and Kubernetes for GKE, monitoring config |

Also: `docs/` (diagrams, [testing](docs/testing.md), [advisor](docs/agent.md)), `tests/system/` (the system test),
`tools/area-explorer/` (draws a region's box), `.github/workflows/` (CI).

## 1. Ride advisor and RAG

Once a route is chosen (✓) or locked, the message box asks the **advisor** instead of planning a new route. The advisor
answers about that route and the current conditions. It never changes the route. Design, keys and known limits are in
[docs/agent.md](docs/agent.md).

**How a turn runs** (`src/api-service/api/advisor/`, diagram 5)

- Gemini 3.1 Flash-Lite (Vertex AI) gets the question, the last 6 turns, a summary of the route (no coordinates) and the
  list of tools, and picks the tools to call. The API runs them at the same time, each with its own time limit. A turn
  has up to 4 rounds and 60 s.
- The page shows each step as it happens ("Checking the weather…"), streamed as NDJSON.
- Ride advice ("should I go?") always covers weather, sunset and hills. Every number in it must come from a tool;
  otherwise the answer is rewritten or replaced by the facts.
- A tool that fails says so, the other tools carry on, and the answer still comes.
- The question is saved in Firestore with a lease before the turn starts, so a reload never runs the turn twice. The
  answer is saved before it is sent, so it is kept even if the browser has closed.

| Tool | Source | Gives |
|---|---|---|
| `search_cycling_knowledge` | rag-service (Chroma) | Passages on rules and safety, with their sources |
| `get_weather` | Open-Meteo | Temperature, wind and rain for the hours of the ride |
| `get_sunset` | Local formula, plus Sunsethue (optional key) | Sunset, dusk and golden hour; with the key, the sunset's quality |
| `get_elevation` | USGS 3DEP | Climb, descent and the steepest part |
| `get_traffic` | TomTom (optional key) | Slow stretches and closures. Also paints the route green, red, dark red or grey |
| `remember_preference` | Firestore | Offers to remember a riding habit; it is saved only when the rider clicks **Remember** |

Street data from OpenStreetMap goes in with the route summary: speed limits, lighting, signals, bike lanes, and stretches
that go against one-way streets.

**RAG** (`src/rag-service/`)

- RAG now provides retrieval for the advisor. The advisor asks `/query` for the 4 closest passages, drops any farther
  than a cosine distance of 0.30, and writes the answer itself with the sources linked.
- The knowledge is 398 passages in Chroma, embedded with `gemini-embedding-001` (256 dimensions). The index is packaged
  in Cloud Storage and restored when Chroma starts (checked by SHA-256), so nothing is embedded again on deploy.
- The code is now one package, `rag/` (settings, schemas, retrieval, indexing, generators, service, agent_tools). One
  Dockerfile has three targets: `development`, `rag` (the API) and `chroma`.

**Evaluation and language style: a first fine-tuning experiment**

We tested the advisor on 25 scenario questions covering 8 kinds of cycling knowledge, and 18 of them (72%) were fully
answered. Three rounds of prompt changes, tried on a preview deployment, made the answers more complete and better
grounded. This was judged by reading the answers; there is no new overall score yet. The answers were still mostly bullet
lists, though, and we would like short spoken paragraphs from a friendly riding partner, which will also suit the voice
assistant we plan. As a first experiment we compared two ways to get there:
- adding a short style text to the prompt;
- supervised fine-tuning of `gemini-3.1-flash-lite` on Vertex AI, with a LoRA adapter.

The 117 training examples include the passages our RAG service actually returns. That way the model learns how to phrase
an answer, while the knowledge base still decides what it says.

![Prompt versus fine-tuning on 39 held-out questions](docs/evaluation/style_prompt_vs_finetune.svg)

On 39 held-out questions, each one answered from the same retrieved passages:
- The fine-tuned model sounds the most natural. It also adds more claims that the sources do not support: 11 of 39
  answers, against 2 with the style text.
- The style text turns every answer into a paragraph (33% with the live prompt), and it stays the best grounded.
- In blind side-by-side judging, the two come out about even (15 : 14).

So for now we keep the prompt with the style text, which needs no retraining. This is only an early experiment. We will
keep improving the training data and the evaluation, and come back to fine-tuning for the final version.

## 2. Kubernetes deployment

The whole app runs in one private GKE cluster, built the way the course's Kubernetes tutorial builds it: Pulumi for the
cloud pieces and plain YAML for the workloads, all in `src/deployment/`. No service code is specific to the cluster.

| Pod (namespace `greenpath`) | Copies | Node pool | Memory (request / limit) |
|---|---|---|---|
| frontend | 2 | web: 3 × e2-standard-2 | 256 MiB / 512 MiB |
| api-service | 14, 900m CPU each (one route at a time per pod) | api: 2 × n2-standard-8, API pods only | 3 GiB / 4 GiB (the tiles it has read stay in memory) |
| rag-service | 2 | web | 512 MiB / 1 GiB |
| vector-db (Chroma) | 1 | web | 512 MiB / 1 GiB |
| model-service | 1, 3 CPUs | model: 1 × e2-standard-4, model pods only | 4 GiB / 8 GiB |

- There is one public entrance: a Gateway (Google's global load balancer) on a static IP, with a 15-minute timeout for
  long route streams. Route requests (`/api/route…`) go straight to the API pods, and a cookie keeps one rider on one
  pod, which keeps the ride it prepared; everything else goes to the frontend. Inside the cluster, services call each
  other by name (`http://api-service:9000`).
- GKE serves precomputed scores only: the frontend hides live scores (`LIVE_SCORES=off`), and one CPU model pod is kept
  for the structure. Route searches are what take CPU, so the API has 14 pods: about 10 riders clicking at once rarely
  wait for one another.
- The nodes are private: they reach the outside APIs through Cloud NAT. Pods act as the same Google service accounts as
  on Cloud Run (Workload Identity), so there are no key files.
- `deploy-k8s.sh` turns `TOMTOM_API_KEY` and `SUNSETHUE_API_KEY` from `.env` into Secrets. Both are optional.

Deploy from inside the deployment container (`cd src/deployment && sh docker-shell.sh`). Before the first deploy, push the
model image with `src/model-service/docker-build-push.sh`.

```sh
cd /app/src/deployment/deploy_base   && pulumi stack select dev --create && pulumi up --stack dev -y   # static IP
cd /app/src/deployment/deploy_images && pulumi stack select dev --create && pulumi up --stack dev -y   # images
cd /app/src/deployment/deploy_k8s    && pulumi stack select dev --create && pulumi up --stack dev -y   # cluster, ~10 min
cd /app/src/deployment && ./scripts/deploy-k8s.sh                                                       # prints http://<IP>
```

Check it with `kubectl -n greenpath get pods -o wide`: there should be 20 pods. The cluster bills by the hour, so take
it down with `./scripts/destroy-k8s.sh` when you are done (the IP and the images stay). Details are in
[src/deployment/README.md](src/deployment/README.md).

## 3. Precomputed and live, Cloud Run and GKE

### Why two of each

The app can run in more than one way. Each pair exists for one reason.

**Cloud Run or GKE: where the GPUs are.**
- Our 6 L4 GPUs are Cloud Run quota, so Cloud Run is the main deployment and scores cells live on GPUs.
- GKE runs the same images the Kubernetes way, but its Model Service runs on CPUs. GKE draws on the separate Compute
  Engine GPU quota, which allows only 1 GPU for the whole project, and L4 machines are often unavailable in the zone.
- With more quota, GKE moves to GPU by adding an L4 node pool and `nvidia.com/gpu: 1` to the model pods; the image does
  not change.

**Live or precomputed: how often the model changes.**
- Precomputed scores belong to one model: the file is named by its `run_id`. Every new model means scoring every cell
  of every region again (`region-builder score`).
- **Early on, live.** The model changed with almost every training run, and scoring whole regions again each time would
  have cost too much GPU time, mostly on cells nobody rides. Live scores only the cells a request needs, with the model
  that is deployed.
- **Later, precomputed.** Once the model is stable, each region is scored once, and most rides plan in seconds without
  waiting for a GPU. Precomputed is now the default. Live stays for trying a new model, for demos, and for cells without
  a score.

### Precomputed and live scores

Each route request needs a score for every aerial cell in its search area (diagram 3, bottom).

| | Precomputed (default) | Live |
|---|---|---|
| Scores come from | `regions/<region>/scores/<run_id>.parquet`, made in advance by `src/region-builder` for every cell of the region | The Model Service, for every cell of every request |
| Model Service is called for | Only cells without a score | Every cell; the 6-hour score cache is skipped |
| Speed | Most rides plan in seconds | Shows the real speed of the model on the GPUs |

The menu under the message box has three settings:

- **Width**: Close, Balanced or Wide (the default). This is how much longer than the shortest route the options may be:
  +50% and at most 2 km longer, +75% and at most 5 km, or +100% and at most 10 km.
- **Scores**: Precomputed or Live.
- **Effort** (Live only, on Cloud Run):
  - **Medium** uses the GPUs that are already running.
  - **Extra** warms up all 6 L4 GPUs; the password is typed into the message box. The API sets the Model Service's
    minimum number of instances to 6.
  - The minimum goes back to 0 after 5 minutes without a route request, or after 2 hours at most. A Cloud Scheduler
    job checks this every minute.
  - Switching back to Medium or to Precomputed turns the GPUs off at once.

Both modes use the same model. `src/api-service/data/baselines/manifest.json` names the `model_run_id`. The deployment
tool refuses to deploy the API if the Model Service's `/health` reports a different one. Both modes also measure "good"
against the same yardstick: the model's own predictions on its training places (`src/api-service/api/yardstick.py`), so a
street has the same colour in both.

### Cloud Run and GKE: two deployments of the same images

Both deployments run at the same time, from the same images in Artifact Registry.

| | Cloud Run (main) | GKE |
|---|---|---|
| Model service | **GPU**: 0–6 instances in us-east4, 1 NVIDIA L4 each, 8 batches at a time | **CPU**: 4 pods × 3 CPUs, one batch at a time each |
| API → model concurrency | `MODEL_MAX_CONCURRENCY=48` | `MODEL_MAX_CONCURRENCY=4` per API copy |
| Scoring a whole area live (Boston, 2,098 cells) | Fast | About 2 minutes |
| GPU warm-up (Effort: Extra) | Yes | No (no GPUs) |
| Scaling and cost | Scales to 0, pay per use | 7 fixed nodes, billed every hour |
| Entrance | A `run.app` URL per service | One static IP through the Gateway |
| Service-to-service calls | HTTPS with ID tokens | Plain HTTP inside the cluster |
| Versions | Every deploy is a new revision; old revisions stay for rollback | Images are tagged by a hash of their files, so a change rolls out new pods |
| Monitoring | Dashboard and alerts | Not yet: the metrics count Cloud Run logs only |
| Deploy with | `python cli.py --deploy --service <model, api or frontend>` | Pulumi + `scripts/deploy-k8s.sh` |

## 4. Frontend

What changed in the app this milestone (`src/frontend/`, Next.js):

- **Planning in one place.** Type a place name for the start and the destination (Photon search), or tap the map.
  Scoring starts as soon as both ends are confirmed. A small menu under the message box picks the route width, the
  score source and the effort.
- **Seeing the model work.** The heat map fills in batch by batch, from blue (poor match) to orange (good match). Three
  routes and the shortest appear as cards with their length, extra distance and match. Hover a route to see it, ✓ to
  choose it, the lock to keep it.
- **Following the advisor.** Each step of the advisor shows while it runs ("Thought for 21s"). Answers come with their
  sources, traffic colours on the route, and a card to remember a riding habit.
- **Map and themes.** Satellite, Map or Plain basemaps; place names and the heat map can each be turned on or off. Light
  and dark themes are in Settings → Appearance.
- **Faster history.** Opening a saved ride uses a per-tab cache of the last 8 rides, filled on hover, and the map flies to
  the ride at once.
- **On the phone.** The app installs as a PWA with a full-screen layout, and route streaming also works in Safari on
  iPhone.

<p>
  <img src="docs/frontend/advisor-light.webp" width="49%" alt="Light theme: the advisor answers when to set off">
  <img src="docs/frontend/routes-dark.webp" width="49%" alt="Dark theme: four routes over the heat map">
</p>

*Left, light theme: the advisor answers when to set off, with weather, sunset and hills. Right, dark theme: the shortest,
efficient, balanced and best-match routes over the heat map.*

### Home page

<!-- Replace the next line with frontend.mp4: open README.md in GitHub's editor and drag the file onto it. -->
https://github.com/user-attachments/assets/7b7409ea-1357-40cf-9f1f-0f9861737458


We wanted the app to feel high-tech, with a sense of AI at work. On the home page, light sweeps across a landscape, and
the message box catches it as the light passes. The same idea runs through the rest of the app: the heat map fills in as
the model scores, the message box glows while a route is being planned, and the chosen route takes on traffic colours.

## 5. CI/CD and tests

[![Lint](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/lint.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/lint.yml)
[![api-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/api-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/api-service.yml)
[![rag-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/rag-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/rag-service.yml)
[![model-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/model-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/model-service.yml)
[![frontend](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/frontend.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/frontend.yml)
[![data pipeline](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/data-pipeline.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/data-pipeline.yml)
[![System test](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/system-test.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/system-test.yml)

GitHub Actions checks every push and pull request:
1. Lint runs on the whole repository (ruff and pre-commit; the same checks also run before each local commit).
2. For each component that changed, its tests run with coverage and its Docker image is built.
3. The system test starts the real frontend and API containers and goes through the app as a user would.

| Component | Tests | Line coverage |
|---|---|---|
| api-service | 424 | 96% |
| rag-service | 55 | 87% |
| model-service | 19 | 99% |
| frontend | 48 (plus ESLint and `next build`) | not measured |
| data-processor, deployment, region-builder, routing-graph | 11, 16, 5, 16 | not measured |
| Whole app (system test) | 5 | n/a |

CI fails if coverage of a Python service drops below 70% (the course asks for 50%). CI builds images but does not push
or deploy them. Deployment is manual through `src/deployment` (sections 2 and 3); deploying on merge is planned. What
runs when, what each kind of test covers, and how to run the tests yourself: [docs/testing.md](docs/testing.md).

Run the app with one command, with no keys and no cloud access. It uses the keyword wish reader and the Boston test
area with its precomputed scores:

```sh
docker compose -f docker-compose.ci.yml up --build
```

Then open http://localhost:3000; the API's own docs are at http://localhost:9000/docs.
- The test area has precomputed scores for about 72% of its cells, and there is no Model Service. A ride is planned in
  full only if all its cells have scores; otherwise it stops with a Model Service error.
- Saving rides and the advisor need the cloud keys of the full setup.

## 6. Monitoring

![Monitoring](docs/architecture/6-monitoring-architecture.png)

- Every service prints one JSON line per request or event. Cloud Logging collects these lines.
- Seven log-based metrics count them, and the dashboard **Cycleur System Health** charts them per hour:
  - frontend uptime;
  - the failure rate of routes, the advisor and the rest of the API;
  - Gemini fallbacks;
  - model batches with missing images;
  - which advisor data sources failed;
  - recent warnings and errors.
- Two alerts email `ALERT_EMAIL`:
  - the home page fails from two or more regions for 10 minutes;
  - more than 20% of route or advisor requests fail within 15 minutes.
- Every line of a request carries its `request_id`. Searching for it in Logs Explorer shows the API, Model Service and
  RAG lines of that request together.
- Model training logs its loss, MAE and accuracy to W&B.
- Everything is created or updated by `./scripts/monitoring.sh`, from `src/deployment/monitoring/`. It covers Cloud Run;
  GKE is not counted yet.

## 7. Sign-in and saved rides

**Firebase Authentication**
- Riders can sign in with Google, with email and password (verification email and password reset), or as a guest
  (anonymous).
- The home page is public. Opening the map signs the visitor in as a guest without a dialog. A guest can upgrade later by
  linking an account, and keeps their rides.
- Every application endpoint of the API checks the Firebase ID token (signature, audience, issuer, expiry). Only the
  health check and the API docs are public, and the frontend holds no admin keys.
- Switching accounts, including in another tab, cancels pending requests and clears the previous user's rides from the
  page.

**Firestore**
- The API is the only part that reads and writes Firestore.
- Rides are stored in `users/{uid}/rides/{ride}`. Each ride has its route versions and its conversation turns, compressed
  to fit Firestore's 1 MiB document limit. Remembered habits are stored in `users/{uid}.memories`.
- The sidebar lists the latest rides. Opening one uses a per-tab cache of the last 8 rides, which is fetched on hover,
  and the map flies to the ride at once.
- Deleting the account deletes its rides and memories.

Local check (real Firebase, disposable users that are deleted afterwards):

```sh
docker compose up -d --build api-service frontend
docker compose exec -T frontend node scripts/auth-smoke.mjs
```

The configuration is in `.env.example`. The `NEXT_PUBLIC_FIREBASE_*` values are public configuration and are built into
the frontend image. If Google sign-in reports `auth/unauthorized-domain`, add the app's address to Firebase
Authentication → Settings → Authorized domains. For GKE, that address is the Gateway IP.

## 8. Next steps

**Routing and the agent**
- [ ] Improve the core route search algorithm
- [ ] Make the advisor more flexible with the questions and requests it can handle
- [ ] Use the rider's real location
- [ ] Routes through several waypoints
- [ ] Click a point on a route to see Street View
- [ ] Visual planning for part of a route on the map
- [ ] Fine-tune the advisor's language style

**Frontend, backend and deployment**
- [ ] Polish the frontend
- [ ] Fix the remaining backend bugs
- [ ] Tune the deployment's workers and threads
- [ ] Scale up to more cities

**Model and product**
- [ ] Refine the model
- [ ] Evaluation
- [ ] Move to mobile
