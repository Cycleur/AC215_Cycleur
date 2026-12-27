"""Erases withdrawn analytics: works through analytics_deletions, one analytics ID at a time.

    python -m api.erasure             (on a schedule, daily is enough; --dry-run only counts what is waiting)

Each ID is erased from analytics_usage (Firestore), Google Analytics and the BigQuery export, twice: at the next run, and again
SETTLE_DAYS after the withdrawal, because Google adds late events to the export for a few days. Only then is the ID itself
forgotten and the rider's receipt marked completed. Every step can be repeated, so an ID that fails is simply tried again at the
next run. Needs GA4_PROPERTY_ID and ANALYTICS_BIGQUERY_DATASET ("project.dataset", or "none" where there is no export); without
them it stops before changing anything, so a copy that was forgotten is never reported as erased.
It runs with its own service account, not the API's (docs/privacy-analytics.md). It prints counts and error types, never an ID."""
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

from api import privacy_store, ride_store as store, usage_analytics
from api.logging import log_event

SETTLE_DAYS = 4
WAIT_S = 300                    # longest wait for one BigQuery statement
SCOPES = ["https://www.googleapis.com/auth/cloud-platform", "https://www.googleapis.com/auth/analytics.edit"]
BIGQUERY = "https://bigquery.googleapis.com/bigquery/v2/projects"
# The tables Firebase / Google Analytics exports, and the columns that identify a browser or a rider in each
TABLES = [(re.compile(r"events_(intraday_)?\d{8}\Z"), ("user_id", "user_pseudo_id")),
          (re.compile(r"users_\d{8}\Z"), ("user_id", None)),
          (re.compile(r"pseudonymous_users_\d{8}\Z"), (None, "pseudo_user_id"))]


class NotConfigured(Exception):
    pass


class Refused(Exception):
    """An answer from Google that is not a success. Its text could repeat the ID, so only the status is kept."""


def settings():
    prop, dataset = os.getenv("GA4_PROPERTY_ID", ""), os.getenv("ANALYTICS_BIGQUERY_DATASET", "")
    if not re.fullmatch(r"\d+", prop):
        raise NotConfigured("Set GA4_PROPERTY_ID to the number of the Google Analytics property.")
    if dataset != "none" and not re.fullmatch(r"[a-z][a-z0-9-]+\.\w+", dataset):
        raise NotConfigured('Set ANALYTICS_BIGQUERY_DATASET to "project.dataset", or to "none" if Analytics is not exported to BigQuery.')
    return prop, None if dataset == "none" else tuple(dataset.split("."))


def session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    return AuthorizedSession(google.auth.default(scopes=SCOPES)[0])


def _json(response):
    if response.status_code != 200:
        raise Refused(f"HTTP {response.status_code}")
    return response.json()


def erase_google_analytics(http, prop, analytics_id):
    """Google accepts the request here and deletes later, on its own schedule."""
    _json(http.post(f"https://analyticsadmin.googleapis.com/v1alpha/properties/{prop}:submitUserDeletion",
                    json={"userId": analytics_id}, timeout=60))


def _query(http, project, sql, analytics_id, browsers=()):
    """Run one statement to its end and return its rows. The IDs are parameters, never part of the SQL."""
    parameters = [{"name": "id", "parameterType": {"type": "STRING"}, "parameterValue": {"value": analytics_id}},
                  {"name": "browsers", "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
                   "parameterValue": {"arrayValues": [{"value": b} for b in browsers]}}]
    answer = _json(http.post(f"{BIGQUERY}/{project}/queries", timeout=90, json={
        "query": sql, "useLegacySql": False, "parameterMode": "NAMED", "timeoutMs": 60000,
        "queryParameters": [p for p in parameters if f"@{p['name']}" in sql]}))
    job, deadline = answer["jobReference"], time.monotonic() + WAIT_S
    while not answer.get("jobComplete"):
        if time.monotonic() > deadline:
            raise TimeoutError
        answer = _json(http.get(f"{BIGQUERY}/{project}/queries/{job['jobId']}", timeout=90,
                                params={"location": job.get("location"), "timeoutMs": 60000}))
    if answer.get("errors"):
        raise Refused("BigQuery error")
    return [[cell["v"] for cell in row["f"]] for row in answer.get("rows", [])]


def export_tables(http, project, dataset):
    names, page = [], None
    while True:
        answer = _json(http.get(f"{BIGQUERY}/{project}/datasets/{dataset}/tables", timeout=60,
                                params={"maxResults": 1000, **({"pageToken": page} if page else {})}))
        names += [t["tableReference"]["tableId"] for t in answer.get("tables", [])]
        page = answer.get("nextPageToken")
        if not page:
            return [(name, columns) for name in names for pattern, columns in TABLES if pattern.match(name)]


def erase_bigquery(http, project, dataset, analytics_id, browsers, found):
    """Delete the rider's rows from every exported table. Google's own ID for the browser finds rows that carry no User-ID;
    `found` is told those IDs before anything is deleted, because the rows that connect them to the rider go too."""
    tables = export_tables(http, project, dataset)
    browsers = set(browsers)
    for name, (user, browser) in tables:
        if user and browser:
            rows = _query(http, project, f"SELECT DISTINCT {browser} FROM `{project}.{dataset}.{name}` "
                                         f"WHERE {user} = @id AND {browser} IS NOT NULL", analytics_id)
            browsers |= {row[0] for row in rows}
    found(sorted(browsers))
    for name, (user, browser) in tables:
        rules = [f"{user} = @id"] * bool(user) + [f"{browser} IN UNNEST(@browsers)"] * bool(browser)
        _query(http, project, f"DELETE FROM `{project}.{dataset}.{name}` WHERE {' OR '.join(rules)}", analytics_id, sorted(browsers))


def due(record, now):
    """'first' | 'final' | None (erased once, waiting for late events)"""
    if now - record["requested_at"] >= timedelta(days=SETTLE_DAYS):
        return "final"
    return None if record.get("erased_once_at") else "first"


def run(http=None, now=None, dry_run=False):
    """Work through the queue. Returns the counts it logs."""
    now = now or datetime.now(timezone.utc)
    queue = list(store.client().collection(privacy_store.ERASURES).stream())
    counts = {"waiting": len(queue), "erased_once": 0, "completed": 0, "failed": 0}
    if dry_run:
        return {**counts, "due": sum(due(s.to_dict(), now) is not None for s in queue)}
    prop, export = settings()
    for snapshot in queue:
        record, step = snapshot.to_dict(), due(snapshot.to_dict(), now)
        if not step:
            continue
        http = http or session()
        try:
            usage_analytics.erase(snapshot.id)
            erase_google_analytics(http, prop, snapshot.id)
            if export:
                erase_bigquery(http, *export, snapshot.id, record.get("browsers", []),
                               lambda browsers: snapshot.reference.set({"browsers": browsers}, merge=True))
        except Exception as error:
            counts["failed"] += 1
            snapshot.reference.set({"attempts": record.get("attempts", 0) + 1, "last_error": type(error).__name__}, merge=True)
            _receipt(record, {"status": "failed"})
            log_event("analytics_erasure_failed", "Erasing one rider's analytics failed; it is tried again at the next run",
                      severity="ERROR", error_type=type(error).__name__,
                      detail=str(error) if isinstance(error, Refused) else None)
            continue
        if step == "first":
            snapshot.reference.set({"erased_once_at": now, "last_error": None}, merge=True)
            _receipt(record, {"status": "pending"})
            counts["erased_once"] += 1
        else:
            _receipt(record, {"status": "completed", "completed_at": now.isoformat(timespec="seconds")})
            snapshot.reference.delete()              # last: until here the ID is needed to try again
            counts["completed"] += 1
    return counts


def _receipt(record, fields):
    if record.get("receipt"):
        store.client().collection(privacy_store.RECEIPTS).document(record["receipt"]).set(fields, merge=True)


def main():
    try:
        counts = run(dry_run="--dry-run" in sys.argv[1:])
    except NotConfigured as error:
        log_event("analytics_erasure_not_configured", str(error), severity="ERROR")
        return 2
    log_event("analytics_erasure_finished", "Analytics erasure finished", **counts)
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
