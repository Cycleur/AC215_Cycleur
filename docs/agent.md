# Cycleur Ride Advisor (Agent)

What the advisor does, why it does it, and how to configure its keys. Describes commit `7616b06` (2026-11-30).

- [Overview](#overview)
- [Features and rationale](#features-and-rationale)
- [Configuring keys](#configuring-keys)
- [Applying the configuration](#applying-the-configuration)
- [Data and privacy](#data-and-privacy)
- [Code map](#code-map)
- [Known limitations](#known-limitations)

## Overview

After choosing a route, the rider asks questions in the chat box. The advisor answers using **that route** and
**current conditions**. It does not plan or change routes.

```
browser ──▶ Next.js proxy ──▶ api-service  POST /advisor/chat
                                  │  Gemini picks tools, the application runs them
                                  ▼
          knowledge · weather · sunset · elevation · traffic · memory
                                  │
browser ◀── one JSON object per line: step (progress) … then answer or error
```

The advisor is used only once a route is **locked** (lock icon) or **chosen** (✓).

## Features and rationale

| Feature | What it does | Why |
|---|---|---|
| Agent loop | Gemini picks tools; the application runs them within a round and time budget (60 s per turn by default). The page shows each step as it happens | Route planning and the question box knew nothing about each other, so answers could not take the route on screen into account |
| Route context and multi-turn chat | Every question carries a summary of the route and the last 6 turns. Conversations are saved with the account | Follow-up questions such as "what about there?" need to be understood |
| Street data | Speed limits, street lighting, traffic lights, bike paths and lanes, surface and one-way violations, from OpenStreetMap | Satellite-image scores say nothing about safety or traffic, and a route may go against a one-way street for a few metres near its ends, where the rider should walk the bike |
| Cycling knowledge (`search_cycling_knowledge`) | Searches the RAG service and links its sources; says so when nothing is found | Rules and safety advice need a source, not the model's memory |
| Weather (`get_weather`) | Temperature, feels-like, wind and rain for the hours of the ride (Open-Meteo) | Whether to set off, and what to wear |
| Sunset (`get_sunset`) | Sunrise, sunset, dusk and golden hour; with a key, also a forecast of sunset quality (Sunsethue) | Whether lights are needed. A local formula gives the times but cannot say how good the sunset will look |
| Elevation (`get_elevation`) | Total climb and descent and the steepest part (USGS 3D Elevation Program) | How hard the ride is. Open-Meteo's elevation was not used because it includes buildings and trees as ground |
| Ride advice | "Should I go?" always yields three recommendations: weather, sunset, hills. Every number must come from a tool, otherwise the answer is rewritten or replaced by the facts | Models invent numbers and miscalculate times |
| Live traffic (`get_traffic`) | Slow stretches, closures, road works and accidents on the streets beside the route (TomTom). Stretches without data are reported as unknown | Questions about riding time depend on current road conditions |
| Traffic colours | After a traffic check the route is painted green (no slowdown seen), red (slow or jam), dark red (closed to cars) or grey (no data). `Settings → Traffic colours`, on by default | Text alone does not show where the slow parts are |
| Long-term memory (`remember_preference`) | When the rider mentions a riding habit, a card appears; only **Remember** saves it. Later questions use it. `Settings → Memory` deletes entries | A new route or another device should not lose the rider's habits, and the rider decides what is kept |

### Memory rules

| Item | Rule |
|---|---|
| Kept | Usual speed (needs a number), feeling cold or heat, attitude to hills, bike type, experience |
| Not kept | Health, addresses and places, one-off plans, feelings about today ("it is cold today") |
| Limit | 20 entries; a new speed replaces the old one |
| Storage | Firestore `users/{uid}.memories`; removed when the account is deleted |
| Effect | A remembered speed replaces the default 15 km/h. Affects answers only, not route planning |

### Traffic rules

- The data describes **motor traffic**, **right now** only. No forecast.
- Ride advice checks traffic only for a ride leaving within the hour.
- Map colours are not saved, so reopening an old ride never shows old traffic.

## Configuring keys

Only two API keys have to be requested, and both are **optional**.

| Variable | Required | Used for | Without it |
|---|---|---|---|
| `TOMTOM_API_KEY` | No | Live traffic and route colouring | The advisor says live traffic is not set up |
| `SUNSETHUE_API_KEY` | No | Sunset quality forecast | Sunset times are still computed locally, without a quality rating |
| Google Cloud identity | **Yes** | Gemini and Firestore | The advisor cannot answer, and history and memory cannot be saved |

Weather (Open-Meteo) and elevation (USGS) need no key.

### Where the keys go

In `.env` at the repository root (ignored by git). **No quotes. Never commit it, and never post a key in a group
chat.**

```bash
TOMTOM_API_KEY=your-key
SUNSETHUE_API_KEY=your-key
```

### TomTom

1. Register with an email address at <https://my.tomtom.com/>. Do not choose "Enterprise sign in (SSO)". The free
   allowance needs no credit card.
2. Open <https://my.tomtom.com/keys> and copy the default "My first API key".
3. Check that the key has **Traffic Flow** and **Traffic Incidents** enabled. Leave the domain whitelist empty,
   because the backend makes the calls.
4. Add the key to `.env`.

| Free allowance per month | Requests | Used by one traffic check, at most |
|---|---|---|
| Speeds (Flow Segment Data) | 20,000 | 24 |
| Incidents (Incident Details) | 2,500 | 1 |

Results for the same route are reused for 2 minutes.

### Sunsethue

1. Register at <https://sunsethue.com/account/signup?fwd=/dev-api/portal>.
2. Get the key from the developer portal and add it to `.env`.

The free tier gives about 1,000 credits a day; one uncached lookup uses 6. For personal and course use, not
commercial use.

### Gemini and Firestore (identity, not an API key)

The advisor calls Gemini through Vertex AI and authenticates as a Google Cloud identity. The project is
`organic-victory-508017-v9`.

| How it runs | Identity |
|---|---|
| Docker Compose on a laptop | `../secrets/llm-service-account.json`, **outside** the repository. `GOOGLE_APPLICATION_CREDENTIALS_CONTAINER` changes the file name |
| Backend run directly on a laptop | Your own `gcloud auth application-default login`, with `GCP_PROJECT` set |
| Cloud Run / GKE | The service account `greenpath-api-service`; no key file |

The identity needs to call Vertex AI (`Vertex AI User`) and to read and write Firestore (`Cloud Datastore User`).
The deployed service account already has the Firestore role. A deployment to another project must grant it; the
first-time setup in the deployment README does not list it.

The web app's `NEXT_PUBLIC_FIREBASE_*` values are public configuration, not secrets. `docker-compose.yml` already
provides defaults.

### Other settings

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Model used by the advisor |
| `LLM_PROVIDER=mock` | `gemini` | Offline stand-in model, free |
| `RAG_SERVICE_URL` | `http://rag-api:8001` | Address of the knowledge service |
| `ADVISOR_BUDGET_S` | 60 | Time limit for one turn, in seconds. Compose does not pass it through; add it if needed |
| `ADVISOR_RAG_MAX_DISTANCE` | 0.30 | Relevance cut-off for knowledge passages. Same as above |

## Applying the configuration

### Local

`docker compose` reads the root `.env` automatically:

```bash
docker compose up -d --build api-service frontend
```

For the model service and the knowledge service, see the root README and each service's README.

> Local and deployed versions share **one Firestore database**. Trying the app locally writes real data.

### Cloud Run

Push new images first:

```bash
cd src/api-service && sh docker-build-push.sh
```

```bash
cd src/frontend && sh docker-build-push.sh
```

Then open the deployment container, which reads the root `.env`:

```bash
cd src/deployment && sh docker-shell.sh
```

Inside the container:

```bash
python cli.py --deploy --service api && python cli.py --test --service api --full
```

```bash
python cli.py --deploy --service frontend && python cli.py --test --service frontend
```

> The `.env` **of whoever deploys** must contain the keys, otherwise the deployed version goes without them.
> On Cloud Run they are environment variables, visible in the console to project members.

### GKE

Follow `src/deployment/README.md` to build the images and run `./scripts/deploy-k8s.sh`. The script turns the two
keys in `.env` into Secrets (`tomtom`, `sunsethue`). After changing a key on a running cluster, restart the backend:

```bash
kubectl -n greenpath rollout restart deployment/api-service
```

### Checking the setup

Choose a route, then ask:

| Question | Configured | Not configured |
|---|---|---|
| "Is there traffic on this route right now?" | A traffic answer, and the route is coloured | Expanding "Thought" shows "Live traffic is not set up on this server" |
| "How is the sunset today?" | The facts include "Sunset quality" | Times only, no rating |

## Data and privacy

| Sent to | What is sent |
|---|---|
| Gemini | The question, recent turns, a route summary (no coordinates), tool results, remembered habits |
| Open-Meteo, Sunsethue | The middle of the route, rounded to about 1 km |
| USGS | Up to 100 points along the route |
| TomTom | Up to 24 points beside the route, and a box around it |

None of the requests to the data services carries the rider's identity. Backend logs record tool names, success and
usage, never questions, answers, coordinates or memory contents. TomTom's speed endpoint takes the key only in the
URL, so the code masks it in request logs.

## Code map

| Part | Location |
|---|---|
| Loop, prompt, ride advice | `src/api-service/api/advisor/loop.py`, `context.py`, `briefing.py` |
| Tools | `src/api-service/api/advisor/tools/` |
| Endpoint and conversation storage | `src/api-service/api/routers/advisor.py`, `api/advisor/persistence.py` |
| Memory storage and endpoints | `src/api-service/api/memory_store.py`, `api/routers/memories.py` |
| Web | `src/frontend/src/components/` (`ConversationPanel.jsx`, `MemoryCard.jsx`, `TrafficLegend.jsx`, `HexMap.jsx`), `hooks/useMemories.js`, `lib/traffic.mjs` |
| Tests | `src/api-service/tests/test_advisor*.py`; `src/frontend/tests/` (`advisor`, `memory`, `traffic`) |

Tests use a scripted model and fake data sources, so they need no keys. At this commit 316 backend and 42 frontend
tests pass.

**Adding a tool:** write a `Tool` in `tools/`, add it to `TOOLS` in `routers/advisor.py`, and say in the prompt in
`context.py` when to use it.

## Known limitations

**Traffic**

- Residential streets and riverside paths mostly have no data. In a point test, primary and secondary roads were
  covered 60 out of 60 times, residential streets 7 out of 30.
- Speeds have not been verified against conditions on the ground.
- Roads are matched by position and direction; the speed endpoint returns no road names.
- Road works and accidents appear in the text but are not coloured on the map.
- TomTom's terms of use (caching, use with AI models) have not been reviewed.

**Memory**

- The model decides when to offer to remember something; phrasings that have not been tried may be missed or
  over-triggered.
- In the turn where a speed is first mentioned, the old speed is still used; the new one applies after **Remember**.
- The text on the card is often in English even when the rider wrote in another language.

**General**

- Outside ride advice the advisor is not given the estimated riding time, so it may fail to answer "how long will
  it take?".
- A route may go against a one-way street within 30 m of the start, the end or a stop. The advisor warns the rider to
  walk the bike there.
- Questions about a clock time ("leaving at 6") are sometimes converted wrongly.
- The elevation service and the sunset forecast occasionally time out or fail.
- There is no rate limit, and every question costs Gemini usage.
- The free tiers of Open-Meteo and Sunsethue do not allow commercial use.
