"""The job that erases withdrawn analytics (api/erasure.py), against a stand-in for Google's APIs."""
from datetime import datetime, timedelta, timezone

import pytest

from api import erasure, privacy_store as privacy, usage_analytics

UID = "rider-1"
NOW = datetime.now(timezone.utc) + timedelta(minutes=1)
LATER = NOW + timedelta(days=erasure.SETTLE_DAYS)


class Answer:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body


class Google:
    """Answers like Google Analytics and BigQuery; `broken` makes one of them fail."""
    def __init__(self, tables=("events_20261220", "events_intraday_20261226", "users_20261220", "pseudonymous_users_20261220", "notes")):
        self.tables, self.deleted_users, self.statements, self.broken, self.slow = tables, [], [], None, False

    def post(self, url, json, timeout):
        if "analyticsadmin" in url:
            assert url.endswith("/v1alpha/properties/123:submitUserDeletion")
            if self.broken == "analytics":
                return Answer({"error": json["userId"]}, 403)
            self.deleted_users.append(json["userId"])
            return Answer({"deletionRequestTime": "2026-12-26T00:00:00Z"})
        if self.broken == "bigquery" and json["query"].startswith("DELETE"):
            return Answer({}, 400)
        self.statements.append((json["query"], {p["name"]: p["parameterValue"] for p in json["queryParameters"]}))
        job = {"jobReference": {"jobId": "j1", "location": "US"}}
        if self.slow:
            return Answer({**job, "jobComplete": False})
        return Answer({**job, "jobComplete": True, "rows": [{"f": [{"v": "browser.1"}]}] if "SELECT" in json["query"] else []})

    def get(self, url, params, timeout):
        if url.endswith("/tables"):
            first = not params.get("pageToken")                   # two pages
            half = self.tables[:2] if first else self.tables[2:]
            return Answer({"tables": [{"tableReference": {"tableId": t}} for t in half], **({"nextPageToken": "2"} if first else {})})
        return Answer({"jobReference": {"jobId": "j1"}, "jobComplete": True})


@pytest.fixture
def withdrawn(database, monkeypatch):
    monkeypatch.setenv("GA4_PROPERTY_ID", "123")
    monkeypatch.setenv("ANALYTICS_BIGQUERY_DATASET", "my-project.analytics_123")
    analytics_id = privacy.set_consent(UID, True, privacy.POLICY_VERSION)["analytics"]["analytics_id"]
    usage_analytics.record(UID, "assistant", "success", 1, {})
    privacy.set_consent("rider-2", True, privacy.POLICY_VERSION)
    usage_analytics.record("rider-2", "assistant", "success", 1, {})
    privacy.set_consent(UID, False, privacy.POLICY_VERSION)
    return analytics_id


def status():
    return privacy.get_privacy(UID)["analytics"]["erasure"]


def usage(database):
    return [v["analytics_id"] for k, v in database.data.items() if k.startswith("analytics_usage/")]


def test_every_copy_is_erased_now_and_again_after_late_events(database, withdrawn):
    google = Google()
    assert erasure.run(google, NOW) == {"waiting": 1, "erased_once": 1, "completed": 0, "failed": 0}
    assert google.deleted_users == [withdrawn] and withdrawn not in usage(database) and len(usage(database)) == 1    # the other rider's stays
    deletes = [(sql, p) for sql, p in google.statements if sql.startswith("DELETE")]
    assert [sql.split("`")[1].rsplit(".", 1)[1] for sql, _ in deletes] == [
        "events_20261220", "events_intraday_20261226", "users_20261220", "pseudonymous_users_20261220"]          # and no other table
    assert all(withdrawn not in sql for sql, _ in google.statements)
    assert deletes[0][0].endswith("WHERE user_id = @id OR user_pseudo_id IN UNNEST(@browsers)")
    assert deletes[0][1] == {"id": {"value": withdrawn}, "browsers": {"arrayValues": [{"value": "browser.1"}]}}
    assert set(deletes[2][1]) == {"id"} and set(deletes[3][1]) == {"browsers"}
    assert status()["status"] == "pending"

    assert erasure.run(Google(), NOW + timedelta(days=1))["erased_once"] == 0      # waits
    again = Google()
    assert erasure.run(again, LATER)["completed"] == 1
    assert again.deleted_users == [withdrawn]
    assert status()["status"] == "completed" and status()["completed_at"]
    assert withdrawn not in repr(database.data)                                    # the ID itself is forgotten last
    assert erasure.run(Google(), LATER)["waiting"] == 0


@pytest.mark.parametrize("broken", ["analytics", "bigquery"])
def test_a_failure_is_shown_and_tried_again(database, withdrawn, broken, capsys):
    google = Google()
    google.broken = broken
    assert erasure.run(google, LATER)["failed"] == 1
    assert status()["status"] == "failed" and f"analytics_deletions/{withdrawn}" in database.data
    assert withdrawn not in capsys.readouterr().out
    google.broken = None
    assert erasure.run(google, LATER)["completed"] == 1 and status()["status"] == "completed"


def test_browser_ids_survive_a_run_that_stops_half_way(database, withdrawn):
    google = Google()
    google.broken = "bigquery"
    erasure.run(google, NOW)
    assert database.data[f"analytics_deletions/{withdrawn}"]["browsers"] == ["browser.1"]


def test_a_slow_statement_is_waited_for(database, withdrawn):
    google = Google(tables=("events_20261220",))
    google.slow = True
    assert erasure.run(google, NOW)["failed"] == 0


@pytest.mark.parametrize("name, value", [
    ("GA4_PROPERTY_ID", ""), ("GA4_PROPERTY_ID", "G-ABC"), ("ANALYTICS_BIGQUERY_DATASET", ""), ("ANALYTICS_BIGQUERY_DATASET", "a`; DROP.x")])
def test_missing_settings_stop_it_before_anything_changes(database, withdrawn, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    before = dict(database.data)
    google = Google()
    with pytest.raises(erasure.NotConfigured):
        erasure.run(google, LATER)
    assert database.data == before and not google.deleted_users


def test_no_export_can_be_stated(database, withdrawn, monkeypatch):
    monkeypatch.setenv("ANALYTICS_BIGQUERY_DATASET", "none")
    google = Google()
    assert erasure.run(google, LATER)["completed"] == 1 and not google.statements


def test_a_dry_run_only_counts(database, withdrawn, monkeypatch):
    monkeypatch.delenv("GA4_PROPERTY_ID")
    before = dict(database.data)
    assert erasure.run(dry_run=True) == {"waiting": 1, "erased_once": 0, "completed": 0, "failed": 0, "due": 1}
    assert database.data == before


def test_a_deleted_account_is_erased_too(database, withdrawn):
    from api import ride_store
    other = privacy.get_privacy("rider-2")["analytics"]["analytics_id"]
    ride_store.delete_user("rider-2")
    google = Google()
    assert erasure.run(google, LATER)["completed"] == 2
    assert other in google.deleted_users and usage(database) == [] and database.data["users/rider-2"] == {"deleted": True}
