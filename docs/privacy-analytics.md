# Privacy, analytics and usage logs

Cycleur keeps two kinds of usage data apart:

| | User analytics | Operational logs |
|---|---|---|
| Purpose | Which features help riders | Running the service: failures, speed, cost |
| Needs consent | Yes, opt-in. Off by default | No. Essential to run the service |
| Sent by | The browser (what is used) and the API (what a request cost) | The API, RAG and model services |
| Goes to | Google Analytics, and `analytics_usage` in Firestore | Cloud Logging |
| Filed under | A random analytics ID | A request ID. No user ID, email or analytics ID |
| Code | `src/frontend/src/lib/analytics*.mjs`, `analytics.js`, `tracker.mjs`; `api/usage_analytics.py` | `api/usage.py`, `api/logging.py`, `rag/logging.py`, `model-service/main.py` |

Neither refers to the other. A withdrawn consent changes nothing in the logs, and nothing in the logs reaches Google Analytics.

## Data flow

```mermaid
flowchart LR
    subgraph Browser
        UI[App] -->|track| S[Allowlist<br/>analytics-events.mjs]
        S --> T{Consent?}
        T -->|no: dropped| X[ ]
        P[PrivacyProvider] -->|start / stop| T
    end
    T -->|yes: events + analytics ID| GA[(Google Analytics)]
    UI -->|Firebase ID token| API[API service]
    P <-->|GET / PUT /users/me/privacy| API
    API <-->|consent, analytics ID,<br/>rides| FS[(Firestore<br/>closed to clients)]
    API -->|only with consent:<br/>analytics ID, cost of a request| U[(analytics_usage)]
    API -->|request ID, latency,<br/>tokens, compute| CL[(Cloud Logging)]
    API --> RAG[RAG service] --> CL
    API --> M[Model service] --> CL
    FS -->|analytics_deletions| J[api.erasure<br/>daily job]
    J -->|erases| GA & U & BQ[(BigQuery export)]
```

## Consent

`users/{uid}` holds the choice:

```json
{"analytics_consent": {"status": "granted", "decided_at": "2026-12-26T12:00:00+00:00", "policy_version": "2026-12-26"},
 "analytics_id": "32 random hex characters",
 "research_consent": {"status": "disabled", "reason": "pending_institutional_review"},
 "erasure_receipt": "random number of the last erasure, if any"}
```

- **States**: `unset` (never answered, or answered an older policy), `granted`, `denied`, `withdrawn`. Only `granted` for the current
  policy version allows analytics. If the choice cannot be read, analytics stay off.
- **Before consent** Firebase's analytics code is not loaded, and events are dropped, not kept for later.
- **Withdrawing** (Settings › Privacy & Data) stops analytics in the browser before the request is sent. It then removes the `_ga`
  cookies and Firebase's installation ID, deletes the analytics ID and queues it for erasure. If the request fails, the browser
  remembers the "no" (`cycleur-analytics-off:{uid}`), stays off, and sends it again on the next visit. Other open tabs see that key and
  stop at once; another device stops when the rider returns to it.
- **A new policy**: change `POLICY_VERSION` in `api/privacy_store.py` and `src/frontend/src/lib/privacy.mjs` (a test compares them).
  Every rider is asked again, and nothing is sent until they answer.
- **Research participation** is always `disabled` (`pending_institutional_review`). The API has no field to turn it on and the switch
  in Settings is disabled. Enabling it needs the review first, then its own consent, separate from analytics.

### The analytics ID

It is random (`uuid4`), not derived from the Firebase uid. The API creates it when consent is given and returns it only to its owner,
after checking the Firebase ID token. Google Analytics receives it as the User-ID. `users/{uid}` is the only place that links the two,
so events are pseudonymous, not anonymous. Allowing analytics again after a withdrawal makes a new ID, which starts with
the next page load because Google's script keeps its own browser ID in memory.

## Event schema

`analytics-events.mjs` lists every event with every value it may carry. Unknown events and parameters are dropped. There is no free
text: a parameter is one of a fixed list, a yes/no, or a whole number with a limit.

| Event | Parameters | Sent when |
|---|---|---|
| `page_view` | `page` | The home screen, map or contact page opens |
| `page_engagement` | `page`, `seconds` | The page is left or hidden; only time on screen counts |
| `feature_use` | `feature` | A feature from the list below is used |
| `map_layer_change` | `layer`, `shown` | The rider picks a map style or switches a map layer (`shown` is not set for a style) |
| `preference_update` | `preference` | A preference is changed. Once per visit for each, not once per click in a colour picker |
| `route_generate` | `mode`, `outcome`, `ride_type`, `stops`, `used_photo`, `route_count`, `seconds`, `distance`, `again`, `in_tutorial` | A route request ends. A description that fails before the API has read it counts as a scenic `error`, though it may have been a question |
| `route_choose` | `route_kind` | The rider ticks a route |
| `route_save` | `stage`, `ride_type`, `stops` | The API has saved a new version of a ride (saving is automatic) |
| `assistant_request` | `outcome`, `seconds` | A question to the ride advisor ends |
| `assistant_feedback` | `rating` | Thumbs up or down on an answer (shown only while analytics are allowed) |

Values:

- **page**: home, map, contact, privacy
- **feature**: ride_photo, locate_me, street_view, version_view, ride_fork, ride_open, tutorial, settings, memory, data_export
- **layer**: basemap, heatmap, routes, points, areas, photos, labels, traffic
- **preference**: theme, heatmap_colours, route_colours, map_colours
- **again**: the ride already had routes for a description, so this one plans it anew
- **mode**: shortest (between the points), scenic (from a description), refine (a change to a chosen route)
- **outcome**: success, error, cancelled; also no_change for a refine that found nothing better
- **ride_type**: one_way, loop. **stops**: 0–10. **route_count**: 0–4
- **distance**: under_5_km, 5_to_10_km, 10_to_20_km, 20_to_40_km, over_40_km
- **route_kind**: shortest, efficient, balanced, preferred. **stage**: shortest, scenic. **rating**: up, down

Never sent: name, email, uid, ride IDs, addresses, coordinates, route geometry, descriptions, questions, answers, photos.

Google Analytics itself also receives browser details and the IP address, as with any request. The page address is replaced by the
site's origin, the referrer is hidden, and advertising storage, Google signals and ad personalisation are off.

Google's tag for this property is a Tag Manager container. It starts Analytics by itself and ignores the settings Firebase sends
afterwards, so `lib/tag-settings.mjs` puts the ID and the settings above in its queue before it loads. After a change to the tag or to
Firebase's version, check in the browser's network tab that `g/collect` requests carry `uid` and that `dl` is only the site.

To add an event: add it to `EVENTS`, call `track()`, and add a row above. Tests fail if the three differ. If it collects something
the Privacy text does not mention, change the text (`LegalDialog.jsx`) and the policy version too.

### Usage records from the API

For a rider who allows analytics, the API stores one `analytics_usage` document per route or advisor request:

| Field | Value |
|---|---|
| `analytics_id` | The rider's random ID |
| `feature` | route_plan, route_prescore, route_generate, route_refine, assistant, assistant_knowledge |
| `outcome`, `latency_ms` | As in the operational logs |
| `llm_calls`, `llm_prompt_tokens`, `llm_output_tokens`, `model_cells`, `model_compute_ms`, `cpu_ms` | Totals for the request, where there are any |
| `at`, `expires_at` | When, and 60 days later |

- Consent and the ID are read from `users/{uid}` in the transaction that writes the record. The browser cannot send either.
- There is no `request_id`. It would connect the rider to the operational logs, which are kept with or without consent.
- They are in Firestore, not Cloud Logging, because log lines of one rider cannot be erased.
- They cost one read and one write per request, after the answer has been sent.
- Costs per rider are estimates: shared resources, such as an idle GPU, are on the real bill but in no record.

### Before turning analytics on

`NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID` turns sending on. Deployed builds have it by default (`src/frontend/Dockerfile`); `docker compose` on
a computer and the CI system test do not. Without it, consent is still asked for and stored, but nothing is sent. To build a site with
analytics off, pass it empty. For a new Google Analytics property, before setting it:

1. Link the Firebase web app to a GA4 property and copy the `G-…` measurement ID.
2. Turn **Enhanced measurement** off. It would record page addresses, clicks and form use outside this schema.
3. Turn off **Google signals** and **granular location and device data**.
4. Set data retention (2 months is the shortest) and register the parameters above as custom dimensions.
5. In the web data stream, turn on redaction of email addresses and URL query parameters.
6. Turn **Reset user data on new activity** off, so retention is not extended by every visit.
7. If the property is exported to BigQuery, set the dataset's default table expiry to 60 days, and set it on tables that exist already.
8. Turn on a Firestore TTL policy for `expires_at` in the collection group `analytics_usage`. Until then those records do not expire.
9. Set up the erasure job below and see one test ID through it.
10. Rebuild the frontend: the value is fixed at build time.

### Erasing analytics

A withdrawal or account deletion adds `analytics_deletions/{analytics_id}` with a `reason` and `requested_at`, and no uid. This job works
through them, from the API's image:

```sh
/.venv/bin/python -m api.erasure             # daily is enough; --dry-run only counts what is waiting
```

| Setting | Value |
|---|---|
| `GA4_PROPERTY_ID` | The property's number, not the `G-…` measurement ID |
| `ANALYTICS_BIGQUERY_DATASET` | `project.dataset` of the export, or `none` if there is no export |
| `FIREBASE_PROJECT_ID`, `FIRESTORE_DATABASE_ID` | As for the API |

For each ID it deletes the `analytics_usage` records, asks the Google Analytics Admin API to delete the user
([`submitUserDeletion`](https://developers.google.com/analytics/devguides/config/admin/v1/rest/v1alpha/properties/submitUserDeletion), v1alpha),
and deletes the rows in the export's `events_*`, `events_intraday_*`, `users_*` and `pseudonymous_users_*` tables.

- **Twice**: at the next run, and again 4 days after the withdrawal, because Google adds late events to the export. Then the ID is forgotten.
- **Status**: `analytics_erasure_receipts/{receipt}` holds pending, completed or failed. The rider's record keeps the receipt's random number,
  so Settings can show progress without the old ID. *Completed* means our copies are gone and Google accepted the request. Google's help page
  gives 7 to 63 days for deletion requests.
- **Failures** are marked and tried again at the next run, and the job exits with 1. Without its two settings it changes nothing and exits with 2.
- **Its own service account**, not the API's: `roles/datastore.user`, `roles/bigquery.jobUser`, `roles/bigquery.dataEditor` on that one
  dataset, and Editor on the Analytics property.
- **Not set up yet**: nothing here schedules it. It has been tested against stand-ins, not against a real property or export.
- **Not covered**: tables or files made from the export. There are none now; add any new one to `TABLES` in `api/erasure.py`.

### Daily totals for the report

[`src/deployment/analytics/daily_totals.sql`](../src/deployment/analytics/daily_totals.sql) adds up the BigQuery export into the dataset
`product_analytics`, which the Data Studio report reads. The totals hold counts, never an ID, so they stay when the raw events expire after
60 days and there is nothing in them for the erasure job to delete. A withdrawn rider's past days stay counted.

| Table | One row per |
|---|---|
| `daily_riders` | Day: active, new and returning riders, riders of the last 28 days, median active minutes |
| `daily_routes` | Day, mode, outcome, distance, ride type and stops: route requests, without the tutorial's |
| `daily_choices` | Day and kind of route chosen |
| `daily_assistant` | Day: questions, answers, thumbs up and down |
| `riders_28d`, view `latest_28d` | Day and funnel step or feature: riders of the last 28 days, who cannot be added up over days |
| `retention` | First day and 1, 7 or 30 days later: how many riders were back on that very day |

It is safe to run again: it replaces the last 5 days, since Google adds late events, and never touches days whose raw events are gone.
It covers only riders who allow analytics. Someone who withdraws and allows again counts as a new rider.

The BigQuery scheduled query "Cycleur daily totals" calls `product_analytics.update_daily_totals()` every day at 17:00 UTC, after
Google's morning export of the day before. It runs under the account of the team member who set it up and stops if that account loses access.
A change to the SQL file takes effect once the file is run again in BigQuery.

The report is [Cycleur riders and features](https://datastudio.google.com/reporting/8abd81bf-6e37-4fc8-b017-de115667bf28) in Data Studio:

- **Riders**: active riders per day and over 28 days, new and returning riders, median active minutes, and who came back after 1, 7 and 30 days
- **Features**: the steps to choosing a route, riders per feature, route requests by outcome, distance, ride type and stops, the route
  chosen, and the Ride Assistant

It is private to its owner and reads the totals with the owner's access, so anyone it is shared with sees every total. Share it only with the
team. A page for resources and cost waits for the billing export and for `analytics_usage` in BigQuery.

## Operational logs

One JSON line each, all with `log_class: "operational"`, `request_id` and `service`.

**Request summary** (`route_completed`, `route_failed`, `request_completed`, `request_failed`): `http_path` (the endpoint's template, such as
`/rides/{ride_id}`), `status_code`, `latency_ms`, `outcome` (success, client_error, server_error, timeout, cancelled), and totals for
the request: `cpu_ms`, `llm_calls`, `llm_prompt_tokens`, `llm_output_tokens`, `model_cells`, `model_compute_ms`.

| Event | Service | Fields | One per |
|---|---|---|---|
| `llm_request` | api, rag | operation, provider, model, outcome (success, timeout, rate_limited, error), error_type, latency_ms, prompt / output / thinking / cached tokens | Gemini call, retries included |
| `model_inference` | api | cell_count, batch_count, compute_ms, device, outcome, latency_ms | Set of cells sent to the Model Service |
| `prediction_completed` | model | input_count, download / decode / inference_ms, device, outcome | Batch |

- `cpu_ms` is processor time spent on planning in the API's own threads. Waiting for another service costs nothing here.
- `compute_ms` is the Model Service's inference time summed over batches, so it can exceed `latency_ms`. It is null with a Model
  Service that does not report `usage` yet.
- Token counts are what Gemini reports, or null. The mock provider logs none.
- `api/usage.py` drops any field that is not on its list. Text, places, uid and analytics ID are not on it.
- `request_id` is new for each request. `advisor_turn` lines also carry a `turn_id`, which matches a saved message, so someone with access
  to both the logs and Firestore could connect the two.
- Cloud Run writes its own request logs with the full address and the caller's IP. They are set up in Google Cloud, not here.

All lines with one `request_id` belong to one request:

```
jsonPayload.log_class="operational" jsonPayload.event="llm_request"
```

## Data access and deletion

| Endpoint | What it does |
|---|---|
| `GET /users/me/privacy` | Consent, policy version, analytics ID (only while allowed), research status |
| `PUT /users/me/privacy` | `{"analytics": "granted" or "denied", "policy_version": "…"}`. 409 for another version, 422 for any other field |
| `GET /users/me/export` | One JSON file: account, consent, memories, picture, usage records, every ride with its versions and messages |
| `DELETE /rides`, `DELETE /rides/{id}` | Delete rides and their conversations |
| `DELETE /users/me` | Delete everything, and the Firebase login |

- **The team** can also read riders' names, emails, activity times, ride descriptions, questions and answers, in the read-only
  [console](../src/deployment/README.md#console-who-uses-it). The Privacy text says so. Access is by Google Cloud permissions, not consent.
- **Authorization**: the owner is always the uid in the verified Firebase ID token. No endpoint accepts another one.
- **Deleting an account** needs a sign-in less than 5 minutes old. Guests are exempt, because they have nothing to sign in with. The first
  step, one transaction, replaces `users/{uid}` with `{"deleted": true}` and queues the analytics ID. That marker blocks late writes and
  stays. Rides are deleted next, then the API deletes the Firebase login, which signs out every device. That needs
  `firebaseauth.users.delete`; without it the browser deletes the login instead (`login_deleted: false`). A token issued before then stays
  valid for up to an hour, but the marker refuses it wherever data is read or saved. If a step fails, the app stays paused and the rider can retry.
- **Known warning: `login_delete_failed`**. The API's service account does not have that permission on Cloud Run (checked 2026-12-27), so
  every account deletion logs this warning with `InsufficientPermissionError`, also under Recent Warnings & Errors on the dashboard. The
  browser then deletes the login, so the deletion still completes: none of the 108 accounts deleted by then had a login left. One would
  stay only if the page closed between the two steps. Before real riders join, either give the service account a custom role with only
  `firebaseauth.users.delete`, or regularly look for logins whose `users/{uid}` is `{"deleted": true}`. The permission covers every login
  in the project and a deleted login cannot be restored, so a bug or a break-in could lock riders out.
- **Corrections**: riders change their name and picture in Settings › Account; for anything else the policy gives the contact address.
- **Not covered**: operational logs, which expire by Cloud Logging's retention, and Firestore backups, which expire (see below).

### Backups and restoring

Firestore's `(default)` database is backed up daily and each backup is kept for 7 days. The privacy policy promises at most 30 days, so
never keep backups longer than that without changing the policy. Delete protection is on. A backup holds no logins (those are in Firebase
Authentication), security rules or TTL policies.

A backup is restored into a new database, never over the live one. Data deleted since the backup comes back in it, so clean it before
riders use it. This has not been rehearsed.

1. Stop writes to the old database, and keep it readable if you can: it holds the record of what was deleted since the backup.
2. Restore: `gcloud firestore databases restore --source-backup=<backup> --destination-database=<new-id>`.
3. Deny all client access to the new database with `firestore.rules`, and turn its TTL policy for `analytics_usage` on again.
4. Delete the rides and data of every `users/{uid}` that has no login in Firebase Authentication, and leave the `{"deleted": true}` marker.
5. From the old database, repeat what happened since the backup: deleted accounts, deleted rides (`deleted: true`), withdrawn consent
   and `analytics_deletions`. If it cannot be read, these are lost: reset every rider's analytics consent, so that all are asked again,
   and tell riders that rides they deleted since the backup may have come back.
6. Set `FIRESTORE_DATABASE_ID` to the new database for the API, the erasure job and the console.
7. Give the new database its own backup schedule and delete protection. Delete the old one once nothing in it is needed.

### The privacy policy page

`/privacy` is open to everyone and shows the English text from `src/frontend/src/lib/privacy-policy.mjs`. It holds only
what is decided and true of the code; a test refuses blanks. The dialog in the app
(`LegalDialog.jsx`) is a summary of it.

### Firestore rules

`src/deployment/firestore/firestore.rules` denies every client. Only the API's service account, which the rules do not apply to, can
read or write. `firebase.json` is beside it. They are **not deployed** by any script here. Compare them with the live rules first
(Firebase console › Firestore › Rules), then from `src/deployment/firestore`:

```sh
firebase deploy --only firestore:rules --project organic-victory-508017-v9
```

`tests/test_firestore_rules.py` checks the file's text. It does not run the rules, which needs the Firebase emulator
(`firebase emulators:start --only firestore`).
