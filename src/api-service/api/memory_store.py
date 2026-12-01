"""The advisor's long-term memory: a few riding habits the rider chose to keep, across rides and devices.

They are a list on the user's own document (users/{uid}.memories), so deleting the account removes them with it. Nothing
is written from what the browser sends: "Remember" names a saved answer, and the habits proposed in that answer are
taken from the server's own copy."""
import time

from fastapi import HTTPException
from pydantic import ValidationError

from api import ride_store as store
from api.advisor.schemas import MAX_MEMORIES, Memory


def valid(items) -> list[dict]:
    """The stored items that still have the expected shape."""
    kept = []
    for item in items or []:
        try:
            Memory.model_validate({k: item.get(k) for k in Memory.model_fields})
        except (ValidationError, AttributeError):
            continue
        kept.append(item)
    return kept[-MAX_MEMORIES:]


def list_memories(uid):
    store._active_user(uid)
    return {"memories": valid((store._user(uid).get().to_dict() or {}).get("memories"))}


def _same(a, b) -> bool:
    """A rider has one usual speed; other habits are the same when they say the same thing."""
    if a["kind"] == "speed" and b["kind"] == "speed":
        return True
    return a["kind"] == b["kind"] and a["text"].casefold() == b["text"].casefold()


def remember(uid, ride_id, turn_id):
    """Keep what the answer to this question proposed. Saying it again replaces the older entry."""
    ref = store._ride(uid, ride_id)
    answer_ref = ref.collection("messages").document(store.valid_id(f"advisor-{store.valid_id(turn_id)}-answer"))
    user_ref = store._user(uid)

    def write(transaction):
        store._active_user(uid, transaction)
        store._existing(ref.get(transaction=transaction))
        answer = answer_ref.get(transaction=transaction)
        proposed = store.unpack(answer.to_dict()).get("memory") if answer.exists else None
        user = user_ref.get(transaction=transaction)
        memories = valid((user.to_dict() or {}).get("memories") if user.exists else [])
        if not proposed:
            raise HTTPException(404, "There is nothing to remember in that answer.")
        for number, item in enumerate(proposed):
            new = Memory.model_validate(item).model_dump(exclude_none=True)
            memories = [m for m in memories if not _same(m, new)]
            if len(memories) >= MAX_MEMORIES:
                raise HTTPException(409, "Memory is full. Delete an entry in Settings first.")
            memories.append({**new, "id": f"{turn_id}-{number}", "at": int(time.time() * 1000)})
        transaction.set(user_ref, {"memories": memories}, merge=True)
        return {"memories": memories}
    return store._transaction(write)


def _keep(uid, wanted):
    user_ref = store._user(uid)

    def write(transaction):
        store._active_user(uid, transaction)
        user = user_ref.get(transaction=transaction)
        memories = [m for m in valid((user.to_dict() or {}).get("memories") if user.exists else []) if wanted(m)]
        transaction.set(user_ref, {"memories": memories}, merge=True)
        return {"memories": memories}
    return store._transaction(write)


def forget(uid, memory_id):
    store.valid_id(memory_id)
    return _keep(uid, lambda m: m.get("id") != memory_id)


def forget_all(uid):
    return _keep(uid, lambda m: False)
