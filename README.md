# Cycleur · Milestone 4

What is still to do, then what changed in this milestone. The full previous README is in the git history
(`git show a98148d:README.md`).

## Still to do
**Owners:** ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square) ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square) ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square) ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)

**Storage**
- [ ] User accounts, and storage for each user's history ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)

- [ ] Shared data storage for the satellite tiles and the road networks (now packed into the image), plus a tool that
      downloads the road network and tiles for a new area automatically and keeps the files organized (like data-collector) ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)

**Routing and the agent**

- [ ] Use speed limits, street lights, turn restrictions and traffic signals: some of it in routing itself, all of it
      recorded for the agent ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [ ] Agent architecture: its own service, or part of api-service; decide which routing information is useful to send to the LLM ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [ ] A place-name (geocoding) API, so the start and the destination can be typed ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [ ] Revisit how the routing search area is divided: should it be smaller? Could we sample every other cell to be 
      faster and plan longer routes?![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [ ] Read through, clean up and consolidate the code ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [ ] Sunset and weather APIs ![Xiaozao](https://img.shields.io/badge/Xiaozao-1f8a66?style=flat-square)
- [ ] Fine-tune a new "Expert" language style ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square)

**Frontend**

- [ ] How the two inputs (the agent and route planning) work together ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [ ] Sign-in and account management ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)



**Backend and deployment**

- [ ] Automated CI/CD ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)
- [ ] Monitoring for the model and the other services ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [ ] W&B logging for model training ![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [ ] Final deployment and integration for milestone 4 ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)


**Evaluation**

- [ ] Model Evaluation: Comparing our model with Gemini 2.5 flash to discuss the necessity of the model training with street view. ![Hailang](https://img.shields.io/badge/Hailang-e07a1f?style=flat-square)![Liufei](https://img.shields.io/badge/Liufei-c2457f?style=flat-square)
- [ ] Service speed test (Model running time/downloading time) (CPUs/GPUs) (GKE/Cloud Run) ![Hongyu](https://img.shields.io/badge/Hongyu-2c64a6?style=flat-square)


**Later (12.1-12.14), smaller ideas**

- [ ] Click a point on a route to see Street View
- [ ] Sign in with Google (in progress)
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
4. [RAG Agent Evaluation and Prompt Optimization](#4-RAG-Agent-Evaluation-and-Prompt-Optimization) improves the quality of the Cycling Advisor's responses
5. [ML Model Evaluation](#5-ML-Model-Evaluation) compares the trained model with direct Gemini satellite scoring against human ratings 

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

## 4. RAG Agent Evaluation and Prompt Optimization

We evaluated the original RAG-powered cycling advisor using 25 scenario-based questions covering eight categories of cycling knowledge. All 25 questions received responses, but only 18 (72%) fully addressed the users' main requests perfectly. The remaining 7 revealed limitations in retrieval relevance, answer completeness, context understanding, and evidence grounding.

We conducted three rounds of iterative prompt engineering to address these limitations, focusing on:

- **Retrieval optimization:** Encouraging multi-query retrieval and targeted follow-up searches to improve knowledge coverage.
- **Answer completeness:** Addressing all major components of a user's question while preserving the original context and conditions.
- **Conversational quality:** Making responses more natural, concise, and appropriate for recreational cyclists.
- **Evidence grounding and hallucination mitigation:** Strengthening evidence requirements, adding illustrative examples, and introducing final response self-checking to reduce unsupported recommendations and incorrect assumptions.

Compared with the original version, the final version demonstrated qualitative improvements in answer completeness, fidelity to user-provided conditions, and evidence grounding. Repeated tests and question variants were also used to assess robustness. Remaining limitations include knowledge base coverage and inconsistent adherence to retrieval instructions.

For the detailed evaluation methodology, test questions, original and optimized responses, and comparative analysis, see the [RAG Evaluation Report](docs/evaluation/Cycleur_RAG_Appendix.docx).

## 5. ML Model Evaluation

We compared Cycleur's trained ML model with direct Gemini 2.5 Flash satellite scoring against one human annotator's ratings on 50 held-out cells across 15 dimensions. Scores were aligned to 0–1; lower mean absolute error (MAE) indicates closer agreement with human ratings.

| Sample | Cells | ML MAE | Gemini MAE |
|---|---:|---:|---:|
| City | 40 | 0.1546 | 0.1566 |
| Farmland | 10 | 0.1239 | 0.1105 |

ML reduced city MAE by 1.3%, while Gemini performed better on farmland. Both 95% bootstrap intervals for the MAE difference included zero, so this pilot does not establish overall ML superiority. Rank and standardized-score checks assessed sensitivity to rating-scale differences; single-annotator subjectivity remains a limitation.

See the [evaluation report](docs/evaluation/Cycleur_Model_Evaluation_Report.docx) for methods and analysis, and the [raw data and comparison tables](docs/evaluation/Cycleur_Evaluation_Data.xlsx) for all three score sources.


