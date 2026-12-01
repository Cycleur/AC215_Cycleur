# Cycleur · Milestone 4

What is still to do, then what changed in this milestone. The full previous README is in the git history
(`git show a98148d:README.md`).

## CI and tests

[![Lint](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/lint.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/lint.yml)
[![api-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/api-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/api-service.yml)
[![rag-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/rag-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/rag-service.yml)
[![model-service](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/model-service.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/model-service.yml)
[![frontend](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/frontend.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/frontend.yml)
[![data pipeline](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/data-pipeline.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/data-pipeline.yml)
[![System test](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/system-test.yml/badge.svg?branch=milestone4)](https://github.com/XiaozaoWang/AC215_Cycleur/actions/workflows/system-test.yml)

GitHub Actions checks every push and pull request: lint on the whole repo, then, for each component that changed, its
tests with coverage and its Docker image. The system test starts the real frontend and API containers and goes through
the app as a user. Coverage: api-service 95%, rag-service 87%, model-service 99% (CI fails below 70%). What runs when,
what each kind of test covers, and how to run them yourself: [docs/testing.md](docs/testing.md).

Run the app with one command, no keys and no cloud access (the keyword wish reader and the Boston test area, with its
precomputed scores):

```sh
docker compose -f docker-compose.ci.yml up --build
```

Then open http://localhost:3000 (the API's own docs: http://localhost:9000/docs). The test area has precomputed scores
for about 72% of its cells, and there is no Model Service: a ride whose cells all have scores is planned in full,
others stop with a Model Service error. Saving rides and the assistant need the cloud keys of the full setup below.

## Firebase Authentication (Phase 1)

The existing homepage is public and appears first, with a compact Google/guest invitation. Opening
the map or starting a ride signs visitors in anonymously without a modal, carrying their description
into the map. Email/account modals open only from explicit actions; signing out returns to the hero.
Sync benefits are marked as coming soon until Phase 2.

The account button sits above Settings in the sidebar. Google, email/password, verification emails,
password reset, guest login and sign-out use Firebase Authentication. Guests upgrade by linking a
credential to their current UID. A credential conflict leaves the guest signed in; choosing
"Sign in to an existing account instead" explicitly switches accounts without transferring rides.

Run the existing local setup:

```sh
docker compose up -d --build api-service frontend
docker compose exec -T api-service /.venv/bin/python -m pytest -q
docker compose exec -T frontend npm test
docker compose exec -T frontend node scripts/auth-smoke.mjs
```

Open http://localhost:3000. Use the same `-p <project>` on every command if an existing Compose
project owns these containers. The opt-in smoke test uses real Firebase, creates disposable users,
checks the local proxy, linking, conflicts and password login, then deletes its users. It sends no emails.
For manual checks, sign in with Google; register with an inbox you control, follow the verification
email and click "I verified my email"; then request a password reset and sign in with the new password.
Start a ride as a guest, upgrade it, and confirm the ride remains. Switch to another account and
confirm its sidebar and conversation do not contain the previous user's rides, including after reload
and while a route request is pending. Also check sign-out in a second open tab.

Configuration is in `.env.example`. Compose supplies the provided public Firebase web configuration;
for Next.js outside Docker, put the `NEXT_PUBLIC_FIREBASE_*` values in `src/frontend/.env.local`.
The Firebase app peer overrides keep Firebase 12 on its matching Node-compatible app packages.
Production builds accept the same values as Docker build arguments because Next.js embeds them at
build time. Add localhost (and any eventual application hostname) to Firebase Authentication's
authorized domains if Google reports `auth/unauthorized-domain`.

For separate local data/LLM accounts, set `GREENPATH_STORAGE_CREDENTIALS=/secrets/data-service-account.json`
only when that mounted account can read `GREENPATH_BUCKET`. Region files use this optional override;
Gemini and service-to-service authentication keep the existing API ADC. Cloud defaults remain unchanged.

The API uses `FIREBASE_PROJECT_ID` and existing Application Default Credentials: the local read-only
service-account mount, or Cloud Run/GKE workload identity. No Admin keys enter the frontend.
All application endpoints require a Firebase ID token, including anonymous tokens; the health
endpoint and API documentation remain public. Token verification checks signature, audience, issuer
and expiry using Firebase Admin. It does not perform the optional per-request revocation lookup.
Email verification status is shown in Account; unverified users can still plan rides in Phase 1.

The proxy forwards user identity in `Authorization` and puts Cloud Run's separate service identity
in `X-Serverless-Authorization`. Internal HTTP and GKE ingress do not require a Cloud Run token.
For a Cloud Run custom domain, set `API_SERVICE_AUDIENCE` to its canonical service URL.
The provider cancels requests and unmounts account state on UID changes, including changes in another
tab. Local rides and preferences are keyed by UID; old unowned ride history is discarded, and linking
keeps the existing guest history. Rides remain browser-local; Firestore ride persistence is not included.

## Still to do
**Owners:** ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square) ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square) ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square) ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)

**Storage**
- [x] Firestore persistence for each user's history ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)

- [x] Shared data storage for the satellite tiles and the road networks (now packed into the image), plus a tool that
      downloads the road network and tiles for a new area automatically and keeps the files organized (like data-collector) ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)

**Routing and the agent**

- [ ] Use speed limits, street lights, turn restrictions and traffic signals: some of it in routing itself, all of it
      recorded for the agent ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [x] Agent architecture: its own service, or part of api-service; decide which routing information is useful to send to the LLM ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [x] A place-name (geocoding) API, so the start and the destination can be typed ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [x] Revisit how the routing search area is divided: should it be smaller? Could we sample every other cell to be 
      faster and plan longer routes?![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [x] Read through, clean up and consolidate the code ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [x] Sunset and weather APIs ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [ ] Fine-tune a new "Expert" language style ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square)

**Frontend**

- [ ] How the two inputs (the agent and route planning) work together ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [x] Sign-in and account management (Phase 1) ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)



**Backend and deployment**

- [x] Automated CI/CD ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [x] Monitoring for the model and the other services ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [x] W&B logging for model training ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [x] Final deployment and integration for milestone 4 ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)


**Evaluation**

- [ ] Model Evaluation: Comparing our model with Gemini 2.5 flash to discuss the necessity of the model training with street view. ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square)![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [ ] Service speed test (Model running time/downloading time) (CPUs/GPUs) (GKE/Cloud Run) ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)


**Later (12.1-12.14), smaller ideas**

- [ ] Click a point on a route to see Street View
- [x] Sign in with Google
- [ ] Image + text (multimodal) input
- [ ] Small local adjustments to a chosen route
- [ ] Routing through several waypoints
- [ ] Use the user's real location
- [ ] Open a planned route in Google Maps navigation
- [ ] Voice input and a voice assistant (Wang's suggestion)

## What we've finished in this milestone

1. [RAG service](#1-rag-service) was reorganized
2. [Kubernetes on GKE](#2-kubernetes-on-gke) is a new way to deploy the whole app
3. [Cloud Run vs GKE](#3-cloud-run-vs-gke): the two deployments side by side

## 1. RAG service

`src/rag-service/` was refactored (same behaviour, cleaner layout):

| Before | Now |
|---|---|
| `service.py`, `generators.py` at the top level | Code in the `rag/` package: `settings`, `schemas`, `retrieval`, `indexing`, `generators`, `service`, `agent_tools` |
| Separate Dockerfiles in `deploy/` | One `Dockerfile`, three targets: `development` (docker compose), `rag` (the API) and `chroma` (Chroma that restores the knowledge from Cloud Storage when it starts) |
| `deploy/` with Cloud Build, `service.yaml`, `plan.json` | Removed. `docker-build-push.sh` builds and pushes the two images (`greenpath-rag-service`, `greenpath-rag-chroma`) and deploys nothing |
| Tests in git | Tests are local only (`src/rag-service/tests/` is ignored) |

- The knowledge is not embedded again on deploy: Chroma downloads the packaged index from Cloud Storage
  (`RAG_INDEX_URI`, checked against `RAG_INDEX_SHA256`, 398 passages) and loads it at startup.
- `rag/agent_tools.py` declares `search_cycling_knowledge` (retrieval only, no answer), ready to be a tool for a
  future route agent.
- Cloud Run: the live `greenpath-rag-service` (API + Chroma sidecar) still runs, but the repo no longer has a
  script that deploys it. On GKE it is deployed with everything else (below).

## 2. Kubernetes on GKE

Built the way the course's Kubernetes tutorial builds it: Pulumi for the cloud pieces, plain YAML for the
workloads. No service code changed; only `src/deployment/` did.

**New in `src/deployment/`**

| Path | What it does |
|---|---|
| `Dockerfile`, `docker-shell.sh`, `docker-entrypoint.sh` | The deployment container now also has kubectl, Pulumi and the GKE login plugin. It uses your gcloud login (no key file) and keeps Pulumi's state in `gs://<project>-pulumi-state-bucket` |
| `deploy_base/` | Pulumi: the Gateway's static IP |
| `deploy_images/` | Pulumi: builds and pushes frontend, api, rag and chroma, tagged by a hash of their files; pins the model's `:gpu` image |
| `deploy_k8s/` | Pulumi: VPC + Cloud NAT, a private GKE cluster, two node pools, Workload Identity |
| `k8s/base/` | The workloads (Deployments, Services, ConfigMaps, ServiceAccounts) |
| `k8s/gke/gateway.yaml` | The one public entrance: a Google load balancer, everything to the frontend, 15-minute timeout |
| `scripts/deploy-k8s.sh`, `scripts/destroy-k8s.sh` | Apply the workloads with this project's settings; take the cluster down in the right order |

**What runs** (namespace `greenpath`)

| Pod | Copies | Node pool |
|---|---|---|
| frontend | 2 | web: 3 × e2-standard-2 |
| api-service | 2 | web |
| rag-service, vector-db (Chroma) | 1 each | web |
| model-service | 4, one per node, 3 CPUs each | model: 4 × e2-standard-4, only model pods allowed |

Only the frontend is public. The other services call each other inside the cluster by name
(`http://api-service:9000`); pods reach Gemini and Cloud Storage as the same Google service accounts Cloud Run
uses (Workload Identity).

**Deploy** (inside `sh docker-shell.sh`; once before: push the model image with `src/model-service/docker-build-push.sh`)

```sh
cd /app/src/deployment/deploy_base   && pulumi stack select dev --create && pulumi up --stack dev -y   # static IP
cd /app/src/deployment/deploy_images && pulumi stack select dev --create && pulumi up --stack dev -y   # images
cd /app/src/deployment/deploy_k8s    && pulumi stack select dev --create && pulumi up --stack dev -y   # cluster, ~10 min
cd /app/src/deployment && ./scripts/deploy-k8s.sh                                                       # prints http://<IP>
```

Check with `kubectl -n greenpath get pods -o wide`. The cluster bills by the hour: take it down with
`./scripts/destroy-k8s.sh` when you are done (the IP and images stay). More in [src/deployment/README.md](src/deployment/README.md).

## 3. Cloud Run vs GKE

The same app, two deployments; they can run at the same time.

| | Cloud Run (live now) | GKE (new) |
|---|---|---|
| Model service | **GPU**: up to 6 instances in us-east4, 1 NVIDIA L4 each, 8 batches at a time | **CPU**: 4 pods × 3 CPUs, one batch at a time each |
| API → model concurrency | `MODEL_MAX_CONCURRENCY=48` | `MODEL_MAX_CONCURRENCY=4` (per API copy) |
| Speed (Boston, 2098 cells) | Fast | About 2 minutes |
| Model image | `greenpath-model-service:gpu` | The same image; with no GPU it scores on the CPU |
| Scaling and cost | Scales to 0, pay per use | Fixed 7 nodes, billed every hour it runs |
| Entrance | A `run.app` URL per service | One static IP through a Gateway |
| Service-to-service calls | HTTPS with ID tokens | Plain HTTP inside the cluster |
| Deploy with | `python cli.py --deploy` / `--test` | Pulumi + `scripts/deploy-k8s.sh` |

Why GKE is on CPU: our 6 L4s are Cloud Run quota. GKE uses the separate Compute Engine GPU quota, which allows
only 1 GPU for the whole project, and L4 machines are often unavailable in the zone. With more quota, GKE moves to
GPU by adding an L4 node pool and `nvidia.com/gpu: 1` to the model pods; the image does not change.
