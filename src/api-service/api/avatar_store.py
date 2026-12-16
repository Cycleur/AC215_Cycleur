"""The rider's own profile picture, chosen in the app instead of the one from their sign-in.
Stored as a data URL on users/{uid}, so it follows the rider to every device and is deleted with the account.
The browser shrinks it to 256 x 256 first, so a real picture is far below MAX_CHARS."""
import base64
import binascii
import re

from fastapi import HTTPException

from api import ride_store as store

MAX_CHARS = 200_000                       # about 150 KB of image; a 256 x 256 JPEG is usually 15-40 KB
DATA_URL = re.compile(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})\Z")
MAGIC = {"jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "webp": (b"RIFF",)}


def checked(image: str) -> str:
    """Return the data URL if it really is a small JPEG, PNG or WebP image, else raise 422."""
    match = DATA_URL.fullmatch(image) if isinstance(image, str) and len(image) <= MAX_CHARS else None
    if not match:
        raise HTTPException(422, "Send a JPEG, PNG or WebP picture under 150 KB.")
    kind, payload = match.groups()
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise HTTPException(422, "The picture could not be read.") from error
    if not raw.startswith(MAGIC[kind]) or (kind == "webp" and raw[8:12] != b"WEBP"):
        raise HTTPException(422, "The picture is not the image type it says it is.")
    return image


def get_avatar(uid):
    store._active_user(uid)
    value = (store._user(uid).get().to_dict() or {}).get("avatar")
    return {"avatar": value if isinstance(value, str) else None}


def _write(uid, value):
    ref = store._user(uid)

    def write(transaction):
        store._active_user(uid, transaction)
        transaction.set(ref, {"avatar": value}, merge=True)
    store._transaction(write)
    return {"avatar": value}


def set_avatar(uid, image):
    return _write(uid, checked(image))


def remove_avatar(uid):
    return _write(uid, None)
