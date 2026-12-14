"""Load bounded saved context and fence each persisted Advisor turn against retries and deletion."""
import math
import time
import uuid

from fastapi import HTTPException
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import ValidationError

from api import memory_store, ride_store as store
from api.advisor import loop
from api.advisor.schemas import ChatRequest, MAX_FULL_POINTS, MAX_HISTORY, MAX_HISTORY_CHARS, MAX_POINTS


def sample_line(coordinates):
    along = [0.0]
    for a, b in zip(coordinates, coordinates[1:]):
        x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
        along.append(along[-1] + math.hypot(x, math.radians(b[1] - a[1])) * 6371000)
    count = min(MAX_POINTS, max(2, math.ceil(along[-1] / 50) + 1))
    points, i = [], 1
    for k in range(count):
        at = along[-1] * k / (count - 1)
        while i < len(coordinates) - 1 and along[i] < at:
            i += 1
        span = along[i] - along[i - 1]
        fraction = min(1, max(0, (at - along[i - 1]) / span)) if span > 0 else 0
        points.append([round(a + (b - a) * fraction, 6) for a, b in zip(coordinates[i - 1], coordinates[i])])
    return points


def thin(coordinates):
    """The route's own vertices, every n-th one when there are too many to carry."""
    step = max(1, math.ceil(len(coordinates) / (MAX_FULL_POINTS - 1)))
    kept = coordinates[::step]
    return kept if kept[-1] == coordinates[-1] else [*kept, coordinates[-1]]


def build_route(version, state):
    result, points = version["result"], version["points"]
    kind = state.get("chosen") or state.get("selected")
    routes = result["routes"]
    chosen = next(r for r in routes if r["kind"] == kind)
    shortest = next((r for r in routes if r["kind"] == "shortest"), routes[0])
    summaries = []
    for route in routes:
        summaries.append({**{k: route[k] for k in ("kind", "distance_m", "detour", "match")},
                          "alternative": bool(route.get("alternative")),
                          "profile": dict(sorted((route.get("profile") or {}).items(), key=lambda item: -item[1])[:5]),
                          "conditions": route.get("conditions"), "scenery": route.get("scenery") or {}})
    end = points.get("destination") or points["origin"]          # a loop has no destination: it ends where it started
    return {"state": "locked" if state.get("locked") else "chosen", "region_id": result["region_id"],
            "origin": {"lat": points["origin"]["lat"], "lon": points["origin"]["lng"]},
            "destination": {"lat": end["lat"], "lon": end["lng"]},
            "shortest_m": shortest["distance_m"],
            "wish": {"text": (version.get("asked") or "")[:2000],
                     "weights": [{"dimension": w["dimension"], "weight": w["weight"]} for w in result.get("weights", [])],
                     "intensity": result.get("intensity", 0), "must_have": result.get("must_have", [])},
            "routes": summaries, "recommended": result["recommended"], "selected": kind,
            "selected_geometry": sample_line(chosen["geometry"]["coordinates"]),
            "full_geometry": thin(chosen["geometry"]["coordinates"])}


def history(ref, before, version_id):
    # Single-field range/order: bounded reads and no composite index or tool-result replay.
    query = ref.collection("messages").where(filter=FieldFilter("order", "<", before))
    records = list(query.order_by("order", direction=firestore.Query.DESCENDING).limit(MAX_HISTORY).stream())
    turns = []
    for snapshot in reversed(records):
        meta = snapshot.to_dict()
        if meta.get("response_status") in ("pending", "failed"):
            continue
        data = store.unpack(meta)
        if data.get("error") or data.get("role") not in ("user", "assistant") or not data.get("text", "").strip():
            continue
        # Carry recommendation wording for follow-ups, never historical tool facts or display steps.
        text = "\n".join([data["text"], *[f"- {r['topic']}: {r['text']}" for r in data.get("recommendations", [])]])
        if meta["version_id"] != version_id:
            text = "[From another route version] " + text
        turns.append({"role": data["role"], "text": text[:MAX_HISTORY_CHARS]})
    return turns


def _refs(uid, request):
    ref = store._ride(uid, request.ride_id)
    version = ref.collection("route_versions").document(store.valid_id(request.route_version_id))
    turn = ref.collection("advisor_turns").document(store.valid_id(request.turn_id))
    return ref, version, turn


def _answer(data):
    return {"type": "answer", "text": data["text"], "message_id": data["id"],
            **{k: data[k] for k in ("turn_id", "route_version_id", "sources", "recommendations", "memory", "steps", "seconds")
               if k in data}}


def begin(uid, request):
    ref, version_ref, turn_ref = _refs(uid, request)
    attempt = uuid.uuid4().hex
    user_id, answer_id = f"advisor-{request.turn_id}-user", f"advisor-{request.turn_id}-answer"
    def claim(transaction):
        store._active_user(uid, transaction)
        user = store._user(uid).get(transaction=transaction)
        memories = memory_store.valid((user.to_dict() or {}).get("memories") if user.exists else [])
        parent = store._existing(ref.get(transaction=transaction))
        snapshot = version_ref.get(transaction=transaction)
        if not snapshot.exists:
            raise HTTPException(404, "Route version not found.")
        saved = snapshot.to_dict()
        old = turn_ref.get(transaction=transaction)
        old = old.to_dict() if old.exists else {}
        if old and (old["version_id"] != request.route_version_id or old["message"] != request.message):
            raise HTTPException(409, "This turn ID already belongs to a different question or route version.")
        if old.get("status") == "completed":
            answer = ref.collection("messages").document(answer_id).get(transaction=transaction)
            if not answer.exists:
                raise HTTPException(409, "The saved answer is unavailable. Reopen the ride.")
            return {"answer": _answer(store.unpack(answer.to_dict()))}
        if old.get("status") == "running" and old["lease_until"] > time.time():
            raise HTTPException(409, "This question is still being answered. Retry in a moment.")
        order = old.get("order")
        next_order = store.next_message_order(ref, parent, transaction)
        if order is None:
            order, next_order = next_order, next_order + 2
        state = old.get("state", saved.get("state", {}))
        turn = {"status": "running", "attempt": attempt, "lease_until": time.time() + max(120, loop.budget_s() + 30),
                "version_id": request.route_version_id, "message": request.message, "order": order, "state": state,
                "client": request.client.model_dump(mode="json")}
        transaction.set(turn_ref, turn)
        question = {"id": user_id, "role": "user", "text": request.message,
                    "turn_id": request.turn_id, "route_version_id": request.route_version_id}
        transaction.set(ref.collection("messages").document(user_id), {
            **store.pack(question), "id": user_id, "version_id": request.route_version_id,
            "order": order, "lane": "messages", "response_status": "pending"})
        transaction.set(ref, {"next_message_order": next_order}, merge=True)
        return {"version": store.unpack(saved), "state": state, "order": order,
                "memories": [{k: m[k] for k in ("kind", "text", "speed_kmh") if k in m} for m in memories]}
    value = store._transaction(claim)
    if "answer" in value:
        return value
    value.update(uid=uid, public=request, attempt=attempt)
    try:
        version, state = value["version"], value["state"]
        value["request"] = None
        if version.get("result") and (state.get("chosen") or state.get("locked")):
            value["request"] = ChatRequest.model_validate({
                "v": 1, "message": request.message, "turn_id": request.turn_id, "ride_id": request.ride_id,
                "client": request.client, "history": history(ref, value["order"], request.route_version_id), "route": build_route(version, state),
                "memories": value["memories"]})
    except (KeyError, StopIteration, IndexError, TypeError, ValidationError) as error:
        fail(value)
        raise HTTPException(409, "Saved route context is incomplete. Reopen or replan the ride before asking.") from error
    except Exception:
        fail(value)
        raise
    return value


def _running(transaction, value):
    ref, version, turn = _refs(value["uid"], value["public"])
    store._active_user(value["uid"], transaction)
    store._existing(ref.get(transaction=transaction))
    if not version.get(transaction=transaction).exists:
        raise HTTPException(404, "Route version not found.")
    snapshot = turn.get(transaction=transaction)
    current = snapshot.to_dict() if snapshot.exists else {}
    if current.get("attempt") != value["attempt"] or current.get("status") != "running":
        raise HTTPException(409, "This attempt is no longer active. Retry to load the saved answer.")
    return ref, turn, current


def complete(value, answer, steps, seconds):
    request = value["public"]
    if not isinstance(answer.get("text"), str) or not answer["text"].strip():
        raise loop.AdvisorError("No answer came back. Please try again.")
    data = {"id": f"advisor-{request.turn_id}-answer", "role": "assistant", "text": answer["text"],
            "question": request.message, "turn_id": request.turn_id, "route_version_id": request.route_version_id,
            "sources": answer.get("sources", []), "steps": steps, "seconds": seconds}
    if answer.get("recommendations"):
        data["recommendations"] = answer["recommendations"]
    if answer.get("memory"):
        data["memory"] = answer["memory"]      # proposed, not kept: "Remember" reads it from here
    packed = store.pack(data)
    def write(transaction):
        ref, turn, current = _running(transaction, value)
        transaction.set(ref.collection("messages").document(data["id"]), {
            **packed, "id": data["id"], "version_id": request.route_version_id,
            "order": current["order"] + 1, "lane": "messages"})
        transaction.set(ref.collection("messages").document(f"advisor-{request.turn_id}-user"),
                        {"response_status": "completed"}, merge=True)
        transaction.set(turn, {"status": "completed"}, merge=True)
        # Conversation writes do not invalidate the frontend's route/selection revision.
        transaction.set(ref, {"at": int(time.time() * 1000)}, merge=True)
    store._transaction(write)
    # The route colours are of this moment only: sent with the answer, not kept, so an old ride never shows old traffic.
    return {**_answer(data), **({"traffic": answer["traffic"]} if answer.get("traffic") else {})}


def fail(value):
    def write(transaction):
        ref, turn, _ = _running(transaction, value)
        transaction.set(turn, {"status": "failed"}, merge=True)
        transaction.set(ref.collection("messages").document(f"advisor-{value['public'].turn_id}-user"),
                        {"response_status": "failed"}, merge=True)
    try:
        store._transaction(write)
    except Exception:
        pass  # Deletion, a newer attempt or an outage must never resurrect records; the lease also expires.
