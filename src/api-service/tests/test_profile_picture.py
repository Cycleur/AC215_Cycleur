"""The rider's own profile picture: kept on their user document, only real small images, gone with the account. The
database is faked (the database fixture of tests/test_rides.py, given to every test file by conftest.py)."""
import base64

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import avatar_store, ride_store as store
from api.auth import require_user
from api.service import app

UID = "route-test-user"
JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 64).decode()
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()


def test_a_picture_is_kept_and_replaced_and_removed(database):
    assert avatar_store.get_avatar(UID) == {"avatar": None}
    assert avatar_store.set_avatar(UID, JPEG) == {"avatar": JPEG}
    assert avatar_store.get_avatar(UID) == {"avatar": JPEG}
    avatar_store.set_avatar(UID, PNG)
    assert database.data[f"users/{UID}"]["avatar"] == PNG
    assert avatar_store.remove_avatar(UID) == {"avatar": None}
    assert avatar_store.get_avatar(UID) == {"avatar": None}


def test_signing_in_again_keeps_the_chosen_picture(database):
    avatar_store.set_avatar(UID, JPEG)
    store.sync_user({"uid": UID, "picture": "https://example.invalid/google-photo.jpg"})
    assert avatar_store.get_avatar(UID) == {"avatar": JPEG}


@pytest.mark.parametrize("image", [
    "https://example.invalid/me.jpg",                                                      # not a data URL
    "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload='x()'/>").decode(),     # SVG can carry script
    "data:image/png;base64," + base64.b64encode(b"\xff\xd8\xff\xe0 a JPEG").decode(),    # says PNG, is JPEG
    "data:image/webp;base64," + base64.b64encode(b"RIFF\x00\x00\x00\x00WAVE").decode(),  # RIFF but not WebP
    "data:image/jpeg;base64,not base64!",
    "data:image/jpeg;base64," + "A" * avatar_store.MAX_CHARS,                              # too big
])
def test_only_small_real_images_are_kept(database, image):
    with pytest.raises(HTTPException) as refused:
        avatar_store.set_avatar(UID, image)
    assert refused.value.status_code == 422
    assert avatar_store.get_avatar(UID) == {"avatar": None}


def test_deleting_the_account_removes_the_picture(database):
    avatar_store.set_avatar(UID, JPEG)
    store.delete_user(UID)
    assert database.data[f"users/{UID}"] == {"deleted": True}
    with pytest.raises(HTTPException) as gone:
        avatar_store.set_avatar(UID, JPEG)
    assert gone.value.status_code == 410


def test_endpoints_keep_each_rider_to_their_own(database):
    client = TestClient(app)
    assert client.put("/users/me/avatar", json={"image": JPEG, "uid": "someone-else"}).status_code == 422
    assert client.put("/users/me/avatar", json={"image": JPEG}).json() == {"avatar": JPEG}
    app.dependency_overrides[require_user] = lambda: {"uid": "other-user"}
    assert client.get("/users/me/avatar").json() == {"avatar": None}
    assert client.delete("/users/me/avatar").json() == {"avatar": None}
    app.dependency_overrides[require_user] = lambda: {"uid": UID}
    assert client.get("/users/me/avatar").json() == {"avatar": JPEG}
    assert client.delete("/users/me/avatar").json() == {"avatar": None}
