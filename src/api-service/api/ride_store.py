"""Per-user Firestore persistence. Only verified claims select the owner path."""
import hashlib
import json
import os
import re
import zlib
from functools import lru_cache

from fastapi import HTTPException
from google.cloud import firestore

PROJECT = "organic-victory-508017-v9"
MAX_RAW = 8_000_000
MAX_DOCUMENT_PAYLOAD = 800_000  # Leave room below Firestore's 1 MiB document limit.
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
RIDE_PARTS = ("messages", "route_versions", "advisor_turns")       # the collections under each ride
META_FIELDS = {"text", "at", "points", "asked", "selected", "chosen", "locked", "current_version_id"}
# asked_image: a small JPEG data URL of the photo the routes were planned for, if the rider sent one
# origin: how the version came about, such as {kind: plan | points | refine | restore, from: parent version}, if known
VERSION_FIELDS = {"points", "plan", "result", "values", "understood", "expand", "thinking", "asked", "asked_image", "progress", "origin"}


def valid_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise HTTPException(422, "Invalid document ID.")
    return value


@lru_cache
def client():
    return firestore.Client(project=os.getenv("FIREBASE_PROJECT_ID", PROJECT), database=os.getenv("FIRESTORE_DATABASE_ID", "(default)"))


def _transaction(callback):
    return firestore.transactional(callback)(client().transaction())


def pack(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True).encode()
    except (ValueError, TypeError) as error:
        raise HTTPException(422, "Ride data must contain finite JSON values.") from error
    if len(raw) > MAX_RAW:
        raise HTTPException(413, "This ride record is too large to save.")
    payload = zlib.compress(raw)
    if len(payload) > MAX_DOCUMENT_PAYLOAD:
        raise HTTPException(413, "This ride record exceeds the Firestore document limit.")
    return {"payload": payload, "encoding": "json+zlib", "raw_bytes": len(raw),
            "stored_bytes": len(payload), "sha256": hashlib.sha256(raw).hexdigest()}


def unpack(document):
    raw = zlib.decompressobj().decompress(document["payload"], MAX_RAW + 1)
    if len(raw) > MAX_RAW:
        raise HTTPException(503, "Saved ride data exceeds the supported size.")
    return json.loads(raw)


def _user(uid):
    # UID is supplied exclusively by require_user; never accept an owner from the body.
    return client().collection("users").document(uid)


def _ride(uid, ride_id):
    return _user(uid).collection("rides").document(valid_id(ride_id))


def _existing(snapshot):
    value = snapshot.to_dict() if snapshot.exists else None
    if not value or value.get("deleted"):
        raise HTTPException(404, "Ride not found.")
    return value


def _active_user(uid, transaction=None):
    snapshot = _user(uid).get(transaction=transaction)
    if snapshot.exists and snapshot.to_dict().get("deleted"):
        raise HTTPException(410, "Account deletion has started. Finish deleting the account or sign out.")


def sync_user(claims):
    ref = _user(claims["uid"])
    profile = {"uid": claims["uid"], "email": claims.get("email"), "name": claims.get("name"),
               "picture": claims.get("picture"), "email_verified": claims.get("email_verified", False),
               "provider": claims.get("firebase", {}).get("sign_in_provider"),
               "updated_at": firestore.SERVER_TIMESTAMP}
    profile["is_anonymous"] = profile["provider"] == "anonymous"
    def write(transaction):
        previous = ref.get(transaction=transaction)
        if previous.exists and previous.to_dict().get("deleted"):
            raise HTTPException(410, "Account deletion has started.")
        fields = dict(profile)
        if not previous.exists:
            fields["created_at"] = firestore.SERVER_TIMESTAMP
        transaction.set(ref, fields, merge=True)
    _transaction(write)
    return {k: v for k, v in profile.items() if k != "updated_at"}


def list_rides(uid, limit=20, after=None):
    _active_user(uid)
    query = _user(uid).collection("rides").order_by("at", direction=firestore.Query.DESCENDING)
    if after:
        cursor = _ride(uid, after).get()
        _existing(cursor)
        query = query.start_after(cursor)
    snapshots = list(query.limit(limit + 1).stream())
    # Deleted tombstones omit `at`, so this single-field query never lists them.
    rows = [{"id": s.id, **{k: v for k, v in s.to_dict().items() if k in META_FIELDS | {"revision"}}} for s in snapshots[:limit]]
    return {"rides": rows, "next": rows[-1]["id"] if len(snapshots) > limit else None}


def get_ride(uid, ride_id, version_id=None):
    _active_user(uid)
    ref = _ride(uid, ride_id)
    parent = _existing(ref.get())
    current = version_id or parent.get("current_version_id")
    version = None
    if current:
        snapshot = ref.collection("route_versions").document(valid_id(current)).get()
        if not snapshot.exists:
            raise HTTPException(404, "Route version not found.")
        version = snapshot.to_dict()
    records = sorted((s.to_dict() for s in ref.collection("messages").stream()), key=lambda m: (m["order"], m["id"]))
    decoded = [(m, unpack(m)) for m in records]
    history, messages = [], []
    completed = {data.get("turn_id") for meta, data in decoded if data.get("role") == "assistant"}
    for meta, data in decoded:
        lane = history if meta["version_id"] != current else messages
        if meta["version_id"] == current and (meta["lane"] == "route" or data["id"] in (f"{current}-question", f"{current}-result")):
            continue  # The current route question/result are rendered from the version itself.
        lane.append(data)
        if meta.get("response_status") in ("pending", "failed") and data.get("turn_id") not in completed:
            lane.append({"id": data["turn_id"] + "-error", "turn_id": data["turn_id"],
                         "route_version_id": meta["version_id"], "role": "assistant", "error": True,
                         "text": "This reply did not finish. Please try again.", "question": data["text"]})
    value = {"id": ride_id, **{k: v for k, v in parent.items() if k in META_FIELDS | {"revision"}},
             **(unpack(version) if version else {}),
             "history": history, "messages": messages,
             "version_id": current}
    if _existing(ref.get())["revision"] != parent["revision"]:
        raise HTTPException(409, "Ride changed while loading. Reopen it to load the latest version.")
    value.update((version or {}).get("state", {}))
    return value


def versions(uid, ride_id):
    _active_user(uid)
    ref = _ride(uid, ride_id)
    _existing(ref.get())
    return {"versions": [{"id": s.id, "raw_bytes": s.to_dict()["raw_bytes"], "stored_bytes": s.to_dict()["stored_bytes"]}
                         for s in ref.collection("route_versions").stream()]}


def next_message_order(ref, parent, transaction):
    if "next_message_order" in parent:
        return parent["next_message_order"]
    # Phase 2 records already have an order; retain them without a migration.
    latest = list(ref.collection("messages").order_by("order", direction=firestore.Query.DESCENDING)
                  .limit(1).stream(transaction=transaction))
    return latest[0].to_dict()["order"] + 1 if latest else 0


def save_ride(uid, ride_id, request):
    ref = _ride(uid, ride_id)
    metadata = request.metadata
    if set(metadata) - META_FIELDS or len(json.dumps(metadata).encode()) > 32_000:
        raise HTTPException(422, "Invalid ride metadata.")
    if "text" in metadata and (not isinstance(metadata["text"], str) or len(metadata["text"]) > 2000):
        raise HTTPException(422, "Invalid ride title.")
    if "at" in metadata and (type(metadata["at"]) is not int or not 0 <= metadata["at"] <= 253402300799000):
        raise HTTPException(422, "Invalid ride timestamp.")
    for field in ("selected", "chosen"):
        if field in metadata and metadata[field] not in (None, "shortest", "efficient", "balanced", "preferred"):
            raise HTTPException(422, "Invalid route selection.")
    if "locked" in metadata and type(metadata["locked"]) is not bool:
        raise HTTPException(422, "Invalid route lock state.")
    current = metadata.get("current_version_id")
    if current:
        valid_id(current)
    packed_version = None
    if request.version:
        valid_id(request.version.id)
        if set(request.version.data) - VERSION_FIELDS or request.version.id != current:
            raise HTTPException(422, "Invalid route version.")
        packed_version = pack(request.version.data)
    packed_messages = []
    for message in request.messages:
        valid_id(message.id)
        if message.id.startswith("advisor-"):
            raise HTTPException(422, "Advisor messages are saved by the API.")
        valid_id(message.version_id)
        if message.data.get("id") != message.id or message.data.get("route_version_id") != message.version_id:
            raise HTTPException(422, "Message identity must match its route version.")
        packed_messages.append((message, pack(message.data)))
    if sum(p["stored_bytes"] for _, p in packed_messages) + (packed_version or {}).get("stored_bytes", 0) > MAX_RAW:
        raise HTTPException(413, "Save fewer conversation records per request.")

    def write(transaction):
        _active_user(uid, transaction)
        snapshot = ref.get(transaction=transaction)
        previous = snapshot.to_dict() if snapshot.exists else {}
        if previous.get("deleted"):
            raise HTTPException(410, "This ride was deleted. Start a new ride.")
        if previous.get("last_mutation_id") == request.mutation_id:
            return {"revision": previous["revision"]}
        revision = previous.get("revision", 0)
        if revision != request.base_revision:
            raise HTTPException(409, "This ride changed on another device. Reopen it before saving.")
        if not previous and not {"text", "at", "current_version_id"} <= set(metadata):
            raise HTTPException(422, "New rides need a title, timestamp and route version.")
        active = metadata.get("current_version_id", previous.get("current_version_id"))
        # All reads precede writes; the parent serializes saves against deletion.
        ids = {m.version_id for m, _ in packed_messages}
        if active:
            ids.add(active)
        existing_versions = {v: ref.collection("route_versions").document(v).get(transaction=transaction) for v in ids}
        for version_id in ids:
            if not existing_versions[version_id].exists and not (request.version and request.version.id == version_id):
                raise HTTPException(422, "Message refers to an unknown route version.")
        if packed_version and existing_versions[active].exists:
            if existing_versions[active].to_dict()["sha256"] != packed_version["sha256"]:
                raise HTTPException(409, "Completed route versions are immutable.")
        message_snapshots = {m.id: ref.collection("messages").document(m.id).get(transaction=transaction)
                             for m, _ in packed_messages}
        order = next_message_order(ref, previous, transaction)
        if packed_version and not existing_versions[active].exists:
            transaction.set(ref.collection("route_versions").document(active), {
                **packed_version, "created_at": firestore.SERVER_TIMESTAMP})
        state = {k: metadata[k] for k in ("selected", "chosen", "locked") if k in metadata}
        if active and state:
            transaction.set(ref.collection("route_versions").document(active), {"state": state}, merge=True)
        for message, packed in packed_messages:
            old = message_snapshots[message.id]
            message_order = old.to_dict()["order"] if old.exists else order
            if not old.exists:
                order += 1
            transaction.set(ref.collection("messages").document(message.id), {
                **packed, "id": message.id, "version_id": message.version_id, "order": message_order, "lane": message.lane})
        transaction.set(ref, {**metadata, "next_message_order": order, "revision": revision + 1, "last_mutation_id": request.mutation_id,
                              "updated_at": firestore.SERVER_TIMESTAMP}, merge=True)
        return {"revision": revision + 1}
    return _transaction(write)


def delete_ride(uid, ride_id):
    ref = _ride(uid, ride_id)
    def mark(transaction):
        snapshot = ref.get(transaction=transaction)
        old = snapshot.to_dict() if snapshot.exists else {}
        if not old.get("deleted"):
            # A small tombstone blocks delayed saves from resurrecting a deleted ride.
            transaction.set(ref, {"deleted": True, "deleted_at": firestore.SERVER_TIMESTAMP,
                                  "revision": old.get("revision", 0) + 1})
    _transaction(mark)
    for name in RIDE_PARTS:
        while documents := list(ref.collection(name).limit(200).stream()):
            batch = client().batch()
            for document in documents:
                batch.delete(document.reference)
            batch.commit()
    return {"deleted": True}


def delete_all(uid):
    # Include tombstones to finish any previously interrupted child deletion.
    for snapshot in _user(uid).collection("rides").stream():
        delete_ride(uid, snapshot.id)
    return {"deleted": True}


def delete_user(uid):
    ref = _user(uid)
    # Keep only a deletion marker: old tokens and delayed saves cannot recreate personal data.
    from api.privacy_store import queue_erasure     # privacy_store imports this module

    def mark(transaction):
        snapshot = ref.get(transaction=transaction)
        analytics_id = (snapshot.to_dict() or {}).get("analytics_id") if snapshot.exists else None
        transaction.set(ref, {"deleted": True})
        if analytics_id:
            queue_erasure(transaction, analytics_id, "account_deleted")
    _transaction(mark)
    for snapshot in ref.collection("rides").stream():
        delete_ride(uid, snapshot.id)
        batch = client().batch()
        batch.delete(snapshot.reference)
        batch.commit()
    return {"deleted": True}
