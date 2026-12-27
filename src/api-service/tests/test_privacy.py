"""Consent, the pseudonymous analytics ID, the data download and account deletion. Uses the Firestore fake from test_rides.py."""
import json
import re
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import PermissionDenied

from firebase_admin import auth as firebase_auth

from api import auth, avatar_store, privacy_store as privacy, ride_store as store
from api.auth import require_user
from api.routers import rides
from api.service import app
from test_rides import mutation

UID = "route-test-user"
client = TestClient(app)


def answer(choice, version=privacy.POLICY_VERSION, **extra):
    return client.put("/users/me/privacy", json={"analytics": choice, "policy_version": version, **extra})


def erasures(database):
    return {path.split("/")[1]: value for path, value in database.data.items() if path.startswith("analytics_deletions/")}


def test_nothing_is_allowed_before_the_rider_answers(database):
    response = client.get("/users/me/privacy")
    assert response.json() == {
        "policy_version": privacy.POLICY_VERSION,
        "analytics": {"status": "unset", "decided_at": None, "analytics_id": None, "erasure": None},
        "research": {"status": "disabled", "reason": "pending_institutional_review"}}
    assert response.headers["cache-control"] == "no-store"
    assert not database.data                                     # asking stores nothing


def test_consent_keeps_status_time_and_policy_version(database):
    given = answer("granted").json()["analytics"]
    stored = database.data[f"users/{UID}"]
    assert stored["analytics_consent"] == {"status": "granted", "policy_version": privacy.POLICY_VERSION,
                                           "decided_at": given["decided_at"]}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", given["decided_at"])
    assert re.fullmatch(r"[a-f0-9]{32}", given["analytics_id"]) and UID not in given["analytics_id"]
    assert client.get("/users/me/privacy").json()["analytics"] == given
    assert answer("granted").json()["analytics"] == given        # the same answer again changes nothing


def test_saying_no_creates_no_analytics_id(database):
    assert answer("denied").json()["analytics"]["status"] == "denied"
    assert database.data[f"users/{UID}"]["analytics_id"] is None and not erasures(database)


def test_withdrawing_drops_the_id_and_queues_its_erasure(database):
    first = answer("granted").json()["analytics"]["analytics_id"]
    withdrawn = answer("denied").json()["analytics"]
    assert (withdrawn["status"], withdrawn["analytics_id"]) == ("withdrawn", None)
    assert answer("denied").json()["analytics"] == withdrawn
    queued = erasures(database)
    assert list(queued) == [first] and queued[first]["reason"] == "consent_withdrawn"
    assert UID not in json.dumps(queued, default=str)            # the queue does not say whose it was
    assert withdrawn["erasure"]["status"] == "pending"           # progress, under a number that is not the old ID
    assert first not in json.dumps(database.data[f"users/{UID}"], default=str)
    assert answer("granted").json()["analytics"]["analytics_id"] != first


def test_a_new_policy_asks_again_and_shares_no_id_until_then(database, monkeypatch):
    first = answer("granted").json()["analytics"]["analytics_id"]
    monkeypatch.setattr(privacy, "POLICY_VERSION", "2999-01-01")
    assert client.get("/users/me/privacy").json()["analytics"] == {"status": "unset", "decided_at": None, "analytics_id": None, "erasure": None}
    assert answer("granted", "2026-12-26").status_code == 409    # an answer to the old text does not count
    assert answer("granted", "2999-01-01").json()["analytics"]["analytics_id"] == first
    monkeypatch.setattr(privacy, "POLICY_VERSION", "3000-01-01")
    assert answer("denied", "3000-01-01").json()["analytics"]["status"] == "withdrawn"
    assert list(erasures(database)) == [first]


@pytest.mark.parametrize("extra", [{"research": "granted"}, {"uid": "someone-else"}, {"analytics_id": "a" * 32}])
def test_research_owner_and_id_cannot_be_sent(database, extra):
    assert answer("granted", **extra).status_code == 422 and not database.data


def test_signing_in_again_keeps_the_answer(database):
    given = answer("granted").json()
    store.sync_user({"uid": UID, "email": "rider@example.invalid"})
    assert client.get("/users/me/privacy").json() == given


def test_each_rider_sees_only_their_own(database):
    mine = answer("granted").json()["analytics"]["analytics_id"]
    store.save_ride(UID, "ride-1", mutation())
    app.dependency_overrides[require_user] = lambda: {"uid": "other-user"}
    assert client.get("/users/me/privacy").json()["analytics"]["status"] == "unset"
    exported = client.get("/users/me/export?uid=" + UID)
    assert exported.json()["rides"] == [] and mine not in exported.text
    assert answer("denied").status_code == 200
    assert database.data[f"users/{UID}"]["analytics_id"] == mine


def test_the_download_holds_everything_stored(database):
    store.sync_user({"uid": UID, "email": "rider@example.invalid"})
    avatar_store._write(UID, "data:image/jpeg;base64,/9j/")
    analytics_id = answer("granted").json()["analytics"]["analytics_id"]
    store.save_ride(UID, "ride-1", mutation())
    store.save_ride(UID, "ride-1", mutation(1, "save-2", "version-2"))
    store.save_ride(UID, "ride-2", mutation())
    store.delete_ride(UID, "ride-2")
    database.data[f"users/{UID}/rides/ride-1/advisor_turns/turn-1"] = {"message": "Is it hilly?", "attempt": "internal"}

    response = client.get("/users/me/export")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["account"]["email"] == "rider@example.invalid" and data["account"]["analytics_id"] == analytics_id
    assert data["account"]["avatar"] and data["account"]["analytics_consent"]["status"] == "granted"
    [ride] = data["rides"]                                       # the deleted ride's marker is left out
    assert {v["id"] for v in ride["route_versions"]} == {"version-1", "version-2"}
    assert all(v["data"]["asked"] == "Quiet roads" for v in ride["route_versions"])
    assert {m["data"]["text"] for m in ride["messages"]} == {"Advice"}
    assert ride["advisor_turns"] == [{"message": "Is it hilly?", "id": "turn-1"}]


def test_deleting_the_account_erases_consent_and_queues_the_analytics_id_once(database):
    analytics_id = answer("granted").json()["analytics"]["analytics_id"]
    store.save_ride(UID, "ride-1", mutation())
    app.dependency_overrides[require_user] = lambda: {"uid": UID, "auth_time": time.time()}
    assert client.delete("/users/me").status_code == 200
    assert client.delete("/users/me").status_code == 200         # a retry after a dropped connection
    assert set(database.data) == {f"users/{UID}", f"analytics_deletions/{analytics_id}"}         # the request went too
    assert database.data[f"users/{UID}"] == {"deleted": True}
    assert erasures(database)[analytics_id]["reason"] == "account_deleted"
    assert client.get("/users/me/privacy").status_code == 410
    assert client.get("/users/me/export").status_code == 410
    assert answer("granted").status_code == 410                  # a late answer cannot bring the record back


def test_only_a_guest_may_delete_without_a_recent_sign_in(database):
    for provider, status in (("password", 401), ("google.com", 401), (None, 401), ("anonymous", 200)):
        app.dependency_overrides[require_user] = lambda p=provider: {
            "uid": f"u-{p}", "auth_time": 1, "firebase": {"sign_in_provider": p}}
        assert client.delete("/users/me").status_code == status, provider


def test_firestore_problems_are_reported_as_unavailable(database, monkeypatch):
    def denied(*args):
        raise PermissionDenied("no access")
    monkeypatch.setattr(store, "_user", denied)
    for response in (client.get("/users/me/privacy"), client.get("/users/me/export")):
        assert response.status_code == 503 and "no access" not in response.text


def test_an_unknown_version_is_refused(database):
    with pytest.raises(HTTPException) as refused:
        privacy.set_consent(UID, True, "2020-01-01")
    assert refused.value.status_code == 409 and not database.data


def test_research_has_its_own_record_and_stays_off(database):
    answer("granted")
    assert database.data[f"users/{UID}"]["research_consent"] == {"status": "disabled", "reason": "pending_institutional_review"}


def test_the_login_goes_last_and_the_browser_is_told_when_it_must_do_it(database, monkeypatch):
    app.dependency_overrides[require_user] = lambda: {"uid": UID, "auth_time": time.time()}
    seen = []
    monkeypatch.setattr(rides, "delete_login", lambda uid: seen.append((uid, dict(database.data))) or False)
    assert client.delete("/users/me").json() == {"deleted": True, "login_deleted": False}
    assert seen == [(UID, {f"users/{UID}": {"deleted": True}})]


@pytest.mark.parametrize("error, deleted", [
    (None, True), (firebase_auth.UserNotFoundError("gone"), True), (PermissionDenied("no role"), False)])
def test_deleting_a_login(monkeypatch, capsys, error, deleted):
    def delete(uid, app):
        if error:
            raise error
    monkeypatch.setattr(auth, "firebase_app", lambda: "app")
    monkeypatch.setattr(firebase_auth, "delete_user", delete)
    assert auth.delete_login(UID) is deleted
    assert UID not in capsys.readouterr().out
