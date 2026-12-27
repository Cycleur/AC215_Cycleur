"""The rider's analytics consent, their pseudonymous analytics ID, and the copy of their data they can download.

Both consent and ID live on users/{uid}, which only this API can read (firestore.rules), so that document is the only link
between an account and its analytics. The ID is random, not derived from the uid, exists only while consent is given, and is
never logged. See docs/privacy-analytics.md."""
import json
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException

from api import ride_store as store

# The version of the privacy text the rider is asked about. Change it whenever that text changes what is collected: every rider
# is then asked again, and no analytics are sent until they answer. The browser sends back the version it was shown, and
# src/frontend/src/lib/privacy.mjs holds the same date (a frontend test compares them).
POLICY_VERSION = "2026-12-26"
# Research participation needs an institutional review first. There is no way to turn it on, here or through the API.
RESEARCH = {"status": "disabled", "reason": "pending_institutional_review"}
# Analytics IDs whose data must be erased (api/erasure.py). No uid is stored with them; no client can read them.
ERASURES = "analytics_deletions"
# How each erasure is going, under a random number that the rider's record keeps, so progress can be shown without the old ID.
RECEIPTS = "analytics_erasure_receipts"


def allowed_id(user):
    """The analytics ID of a rider who allows analytics under the current policy, or None."""
    consent = user.get("analytics_consent") or {}
    allowed = not user.get("deleted") and consent.get("status") == "granted" and consent.get("policy_version") == POLICY_VERSION
    return user.get("analytics_id") if allowed else None


def _view(user):
    """What the browser may know. An answer to an older policy counts as no answer."""
    consent = user.get("analytics_consent") or {}
    current = consent.get("policy_version") == POLICY_VERSION
    status = consent.get("status", "unset") if current else "unset"
    decided = consent.get("decided_at") if current else None
    return {"policy_version": POLICY_VERSION,
            "analytics": {"status": status, "decided_at": decided,
                          "analytics_id": allowed_id(user), "erasure": _erasure(user)},
            "research": RESEARCH}


def _erasure(user):
    """How the erasure after the last withdrawal is going: {status: pending | completed | failed, requested_at, completed_at}"""
    if not user.get("erasure_receipt"):
        return None
    snapshot = store.client().collection(RECEIPTS).document(user["erasure_receipt"]).get()
    receipt = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return {k: receipt.get(k) for k in ("status", "requested_at", "completed_at")} if receipt else None


def queue_erasure(transaction, analytics_id, reason, receipt=None):
    now = datetime.now(timezone.utc)
    transaction.set(store.client().collection(ERASURES).document(analytics_id), {"reason": reason, "requested_at": now, "receipt": receipt})
    if receipt:
        transaction.set(store.client().collection(RECEIPTS).document(receipt),
                        {"status": "pending", "requested_at": now.isoformat(timespec="seconds")})


def get_privacy(uid):
    snapshot = store._user(uid).get()
    user = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if user.get("deleted"):
        raise HTTPException(410, "Account deletion has started.")
    return _view(user)


def set_consent(uid, granted, policy_version):
    """Record the answer with the server's time. Withdrawing drops the analytics ID, so allowing it again starts a new one that
    cannot be joined to the old."""
    if policy_version != POLICY_VERSION:
        raise HTTPException(409, "The privacy policy has changed. Reload the page to read the current version.")
    ref = store._user(uid)

    def write(transaction):
        store._active_user(uid, transaction)
        snapshot = ref.get(transaction=transaction)
        user = (snapshot.to_dict() or {}) if snapshot.exists else {}
        previous, analytics_id = user.get("analytics_consent") or {}, user.get("analytics_id")
        if granted:
            status = "granted"
        else:
            status = "withdrawn" if previous.get("status") in ("granted", "withdrawn") else "denied"
        if previous.get("status") == status and previous.get("policy_version") == policy_version and bool(analytics_id) == granted:
            return                                  # the same answer again keeps the time it was first given
        fields = {"analytics_consent": {"status": status, "policy_version": policy_version,
                                        "decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                  "analytics_id": (analytics_id or uuid.uuid4().hex) if granted else None,
                  "research_consent": RESEARCH}     # its own record, never part of the answer about analytics
        withdrawn = analytics_id and not granted
        if withdrawn:
            fields["erasure_receipt"] = uuid.uuid4().hex
        transaction.set(ref, fields, merge=True)
        if withdrawn:
            queue_erasure(transaction, analytics_id, "consent_withdrawn", fields["erasure_receipt"])
    store._transaction(write)
    return get_privacy(uid)


def _dump(value):
    # Firestore timestamps become ISO text
    return json.dumps(value, ensure_ascii=False, default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v))


def _documents(ref, name):
    for snapshot in ref.collection(name).stream():
        value = snapshot.to_dict()
        data = store.unpack(value) if "payload" in value else {}
        kept = {k: v for k, v in value.items() if k not in ("payload", "encoding", "raw_bytes", "stored_bytes", "sha256",
                                                            "attempt", "lease_until")}
        yield {**kept, "id": snapshot.id, **({"data": data} if data else {})}


def export(uid):
    """Everything stored about this rider, as the parts of one JSON document. The account and the list of rides are read before
    the first part is returned, so a refusal is still an HTTP error; the rides are then read one at a time to keep memory flat."""
    snapshot = store._user(uid).get()
    user = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if user.get("deleted"):
        raise HTTPException(410, "Account deletion has started.")
    from api.usage_analytics import of              # usage_analytics imports this module
    analytics_id = user.get("analytics_id")
    usage = [s.to_dict() for s in of(analytics_id).stream()] if analytics_id else []
    rides = [(s.id, s.reference) for s in store._user(uid).collection("rides").stream() if not s.to_dict().get("deleted")]

    def parts():
        yield (f'{{"exported_at": {_dump(datetime.now(timezone.utc))}, "account": {_dump(user)}, '
               f'"research": {_dump(RESEARCH)}, "usage": {_dump(usage)}, "rides": [')
        first = True
        for ride_id, ref in rides:
            ride = ref.get()
            value = ride.to_dict() if ride.exists else {"deleted": True}
            if value.get("deleted"):
                continue                            # deleted while the file was being written
            yield ("" if first else ",\n") + _dump({**value, "id": ride_id,
                                                    **{name: list(_documents(ref, name)) for name in store.RIDE_PARTS}})
            first = False
        yield "]}"
    return parts()
