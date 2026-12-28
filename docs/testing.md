# Testing and Continuous Integration

This report describes how Cycleur is tested and how the CI pipeline validates each change. It covers the application
services (frontend, api-service, model-service, rag-service), the data pipeline components and the deployment tooling.

## 1. Summary

| Component | Test suite | Tests | Line coverage | CI workflow |
|---|---|---|---|---|
| api-service | `src/api-service/tests/` | 424 | 96% | `api-service.yml` |
| rag-service | `src/rag-service/tests/` | 55 (+1 opt-in) | 87% | `rag-service.yml` |
| model-service | `src/model-service/tests/` | 19 | 99% | `model-service.yml` |
| frontend | `src/frontend/tests/` | 48 | not measured | `frontend.yml` |
| data-processor, deployment, region-builder, routing-graph | `tests/` in each folder | 11, 16, 5, 16 | not measured | `data-pipeline.yml` |
| whole application | `tests/system/` | 5 | n/a | `system-test.yml` |
| whole repository | lint only | n/a | n/a | `lint.yml` |

Coverage is enforced at 70% for the three Python services (the course requirement is 50% for API and backend code).

## 2. Tools

| Purpose | Tool | Configuration |
|---|---|---|
| Python tests and coverage | pytest, pytest-cov (coverage.py) | `[tool.pytest.ini_options]` and `[tool.coverage.*]` in each service's `pyproject.toml` |
| Python lint | ruff | `ruff.toml` (rules E9 and F: syntax errors, undefined names, unused imports and variables) |
| Pre-commit checks | pre-commit | `.pre-commit-config.yaml` (ruff, YAML syntax, files over 1 MB, private keys) |
| Frontend lint | ESLint 9 with `eslint-config-next` | `src/frontend/eslint.config.mjs` |
| Frontend tests | Node test runner (`node --test`) | `npm test` in `src/frontend/package.json` |
| System environment | Docker Compose | `docker-compose.ci.yml` |
| CI | GitHub Actions | `.github/workflows/` |

## 3. CI pipeline

### 3.1 Workflows

| Workflow | Trigger (push or pull request) | Jobs | Fails on |
|---|---|---|---|
| `lint.yml` | any change | pre-commit on all files | any check |
| `api-service.yml` | `src/api-service/**` | tests with coverage; Docker image | test failure, coverage below 70%, image build error |
| `rag-service.yml` | `src/rag-service/**` | tests with coverage; Docker image | same |
| `model-service.yml` | `src/model-service/**`, `src/model-training/package/trainer/network.py` | tests with coverage (CPU PyTorch); Docker image (CUDA PyTorch) | same |
| `frontend.yml` | `src/frontend/**` | ESLint and tests; Docker image (runs `next build`) | lint error (warnings do not fail), test failure, build error |
| `data-pipeline.yml` | any data component or `src/deployment/**` | tests of 3 components; Docker image of each of the 7 components, one job per component | test failure, image build error |
| `system-test.yml` | every pull request; pushes to `src/api-service/**`, `src/frontend/**`, `docker-compose.ci.yml`, `tests/system/**` | start the frontend and API containers, run `tests/system` | any step |

`api-service.yml` and `rag-service.yml` call the reusable workflow `_python.yml` (sync from `uv.lock`, run pytest with
coverage, publish the report, build the image). `model-service.yml` writes the same jobs out because it installs the
CPU build of PyTorch for tests and copies the training network into the build context before building the image.

### 3.2 Trigger policy

- Each workflow is limited to its component's paths, so a change rebuilds and retests only the affected component.
  Markdown files are excluded (`"!**/*.md"`).
- Datasets, labels and model artifacts are stored in Cloud Storage and versioned with DVC (`src/data-versioning`), not
  in git, so new data does not trigger any workflow. The one data file in git that the API depends on,
  `src/api-service/data/baselines/manifest.json` (the model run whose scores are served), is inside
  `src/api-service/`, so changing it reruns the API tests.
- CI does not deploy. Images are built to verify that they build and are not pushed; no credentials or repository
  secrets are used. Deployment is manual through `src/deployment` (deploy-on-merge is planned for Milestone 5).

### 3.3 Reports

- Pass/fail status appears on each commit, on pull requests and in the Actions tab; the README shows one badge per
  workflow.
- For the Python services, the run's Summary page contains a per-file coverage table, and `coverage.xml` is attached
  to the run as an artifact.
- When the system test fails, the workflow prints the container logs.

## 4. Test strategy

### 4.1 Test levels

| Level | Scope | Examples |
|---|---|---|
| Unit | a single function or class, no I/O | `api-service/tests/test_route_search.py`, `test_road_graph.py`, `test_score_math.py`; `rag-service/tests/test_indexing.py`; `model-service/tests/test_scorer.py`; `data-processor/tests/`; `routing-graph/tests/` |
| Integration | several modules through the HTTP API (FastAPI `TestClient`), external services replaced | `api-service/tests/test_route.py` (route planning, road graph, scoring and the NDJSON stream), `test_network.py` (the state network in tiles: same rides as on the whole graph, error codes, caches, baseline), `test_advisor*.py` (agent loop, tools, persistence), `test_rides.py`; `rag-service/tests/test_service.py`; `model-service/tests/test_main.py` |
| Invariants | the rules every route search keeps, on the fixed regression cases of the Boston test region with every preference ([docs/routing/search-interface.md](routing/search-interface.md)) | `api-service/tests/test_route_invariants.py` |
| System | the deployed containers, through the frontend | `tests/system/test_app.py` |

### 4.2 Test doubles

External services are replaced so that the suites run offline, without credentials and without cost:

| Component | Replaced dependency | Replacement |
|---|---|---|
| api-service | Gemini | scripted model responses; keyword parser `api/fake_llm.py` |
| | Model Service | stubbed client |
| | Cloud Storage regions | Boston test region in `tests/data/regions` |
| | Firestore | in-memory fake (`database` fixture) |
| | Firebase Auth | dependency override |
| | weather, sunset, elevation, traffic APIs | synthetic responses |
| rag-service | Chroma | stub client and collection |
| | Gemini embeddings and generation | mocks |
| model-service | trained network (`artifacts/`, not in git) | a network whose outputs are the image's mean brightness |
| | Cloud Storage cell index and tiles | in-memory bucket |
| | GPU | CPU |
| frontend | API and Firebase | stubbed `fetch` and modules |

### 4.3 Privacy, analytics and usage logs

| Rule | Tested in |
|---|---|
| Consent, its time and policy version, withdrawal, a new policy, no way to join research | `api-service/tests/test_privacy.py` |
| A rider reaches only their own data; the download is complete; deleting an account leaves only its marker | `api-service/tests/test_privacy.py`, `test_auth.py` |
| Usage lines hold tokens, latency, compute and outcome, and no text or identity | `test_usage.py` in api-service and rag-service, `model-service/tests/test_main.py` |
| Usage records exist only with consent, under the random ID, and hold no text, place or request ID | `api-service/tests/test_usage_analytics.py` |
| Withdrawn analytics are erased from every copy, twice; failures are shown and tried again | `api-service/tests/test_erasure.py` |
| Nothing is loaded or sent before consent; free text and coordinates cannot enter an event | `frontend/tests/analytics.test.mjs` |
| The browser stays off when consent is unknown or a withdrawal could not be saved, and stops when another tab withdraws; the policy text names every provider and has no blanks | `frontend/tests/privacy.test.mjs` |
| The documented event schema and the policy version match the code | the same two frontend files |
| Firestore is closed to clients (the rules' text only, not run in the emulator) | `deployment/tests/test_firestore_rules.py` |

Not covered: a real Google Analytics property or BigQuery export, and erasing data there (the tests use stand-ins). Consent,
all ten events, withdrawal and account deletion were checked by hand on Cloud Run against the real property on 2026-12-27. See [privacy-analytics.md](privacy-analytics.md).

### 4.4 System test environment

`docker-compose.ci.yml` runs the production images of the frontend and the API with no external dependencies:

- `LLM_PROVIDER=mock`: preferences are parsed by the keyword parser instead of Gemini.
- `REGIONS_ROOT=/app/tests/data/regions`: the API reads the Boston test region bundled in its image instead of Cloud
  Storage, with precomputed scores, so no Model Service is needed.
- `FIREBASE_AUTH_EMULATOR_HOST`: Firebase Admin verifies ID tokens as in the Auth emulator (project and issuer are
  checked, the signature is not). The test creates its own token (`guest_token()` in `tests/system/test_app.py`), so
  no Firebase account is created. This variable is set only in this file; the cloud deployment sets its environment
  separately.

The test route (1.6 km) was chosen so that every cell it covers has a precomputed score. About 72% of the test region's
cells have one; elsewhere a route requires the Model Service.

The system test checks that the website and the app load, that the frontend proxies to the API, that a route request streams
cell colours and ends with exactly one result containing the four route types, that a ride outside the region is
rejected with 422 before streaming, and that unauthenticated requests receive 401.

## 5. Coverage

Coverage is measured on application code only (`source_pkgs` in each `pyproject.toml`); tests and third-party code are
excluded. In api-service every module is between 69% and 100%; the two lowest, `api/llm.py` (69%) and
`api/advisor/model.py` (72%), are thin wrappers around the Gemini client. In rag-service the lowest module is
`rag/indexing.py` (76%: index packaging and Chroma serving). In model-service the only uncovered line is the optional
`TORCH_THREADS` setting. The command-line entry point of `rag-service/cli.py` (`if __name__ == "__main__":`) is
excluded from measurement.

## 6. Not covered by CI

| Not covered | Reason | Verified by |
|---|---|---|
| Live Gemini, the GPU Model Service, Chroma with the knowledge base | require credentials and incur cost | `python cli.py --test --service <model\|api\|frontend>` in `src/deployment` after each deployment; the model check requires 50 validation cells to match training |
| Browser interaction (clicking through the UI) | sign-in requires the production Firebase project | `node scripts/auth-smoke.mjs` in `src/frontend` (opt-in; creates and deletes its own users) and the manual checklist in the README |
| `rag-service/tests/test_stack.py` | requires Chroma with stored vectors | opt-in with `RAG_STACK_CHECK=1` |

## 7. Running the tests locally

Prerequisites: [uv](https://docs.astral.sh/uv/) and Docker. Node.js 22 for the frontend (or the frontend dev
container).

Pre-commit hooks (once per clone; runs the checks of `lint.yml` before every commit):

```sh
pip install pre-commit && pre-commit install
pre-commit run --all-files
```

api-service and rag-service, from the service folder:

```sh
uv run pytest --cov --cov-report=term-missing
```

model-service, from `src/model-service` (its lock file targets Linux; this installs the CPU build of PyTorch as CI does):

```sh
uv venv --python 3.12
uv pip install -r pyproject.toml --group dev --no-sources --torch-backend cpu
.venv/bin/pytest --cov --cov-report=term-missing
```

Frontend, from `src/frontend` (or `docker compose exec frontend npm test` in the dev container):

```sh
npm ci
npm run lint
npm test
```

data-processor, deployment and region-builder, from the component folder; routing-graph uses region-builder's environment:

```sh
uv run --with pytest python -m pytest tests
uv run --project ../region-builder --with pytest python -m pytest tests     # in src/routing-graph
```

System test, from the repository root:

```sh
docker compose -f docker-compose.ci.yml up --build --detach --wait
uvx pytest -v tests/system
docker compose -f docker-compose.ci.yml down
```
