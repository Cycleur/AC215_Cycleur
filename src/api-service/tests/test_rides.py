"""Offline storage contracts and ownership; integration validation runs on Cloud Run."""
import copy

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import PermissionDenied

from api import ride_store
from api.auth import require_user
from api.routers.rides import RideWrite
from api.service import app


class Snapshot:
    def __init__(self, ref, value):
        self.reference, self.id, self.value = ref, ref.path.split('/')[-1], copy.deepcopy(value)
        self.exists = value is not None

    def to_dict(self):
        return copy.deepcopy(self.value)


class Ref:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def document(self, id):
        return Ref(self.db, self.path + '/' + id)

    def collection(self, id):
        return Ref(self.db, self.path + '/' + id)

    def get(self, transaction=None):
        if transaction:
            assert not transaction.writes, 'Firestore forbids read-after-write'
        return Snapshot(self, self.db.data.get(self.path))

    def order_by(self, key, **kwargs):
        return Query(self, key=key)

    def where(self, *, filter):
        if filter.op_string == "==":
            return Query(self, equal=(filter.field_path, filter.value))
        return Query(self, before=filter.value)

    def set(self, data, merge=False):
        tx = Transaction(self.db)
        tx.set(self, data, merge)
        tx.commit()

    def delete(self):
        self.db.data.pop(self.path, None)

    def limit(self, count):
        return Query(self, count=count)

    def stream(self):
        return Query(self).stream()


class Query:
    def __init__(self, ref, key=None, count=10000, after=None, before=None, equal=None):
        self.ref, self.key, self.count, self.after, self.before, self.equal = ref, key, count, after, before, equal

    def limit(self, count):
        return Query(self.ref, self.key, count, self.after, self.before, self.equal)

    def start_after(self, snapshot):
        return Query(self.ref, self.key, self.count, snapshot.id, self.before)

    def order_by(self, key, **kwargs):
        return Query(self.ref, key, self.count, self.after, self.before)

    def stream(self, transaction=None):
        if transaction:
            assert not transaction.writes, "Firestore forbids read-after-write"
        rows = [Snapshot(Ref(self.ref.db, path), data) for path, data in self.ref.db.data.items()
                if path.startswith(self.ref.path + '/') and path.count('/') == self.ref.path.count('/') + 1
                and (self.key is None or self.key in data)
                and (self.equal is None or data.get(self.equal[0]) == self.equal[1])
                and (self.before is None or data.get("order", 0) < self.before)]
        if self.key:
            rows.sort(key=lambda s: s.value[self.key], reverse=True)
        if self.after:
            rows = rows[next(i for i, s in enumerate(rows) if s.id == self.after) + 1:]
        yield from rows[:self.count]


class Transaction:
    def __init__(self, db):
        self.db, self.writes = db, []

    def set(self, ref, data, merge=False):
        self.writes.append((ref.path, data, merge))

    def delete(self, ref):
        self.writes.append((ref.path, None, False))

    def commit(self):
        for path, data, merge in self.writes:
            if data is None:
                self.db.data.pop(path, None)
            elif merge:
                # Fields used here only need shallow top-level merges.
                self.db.data[path] = {**self.db.data.get(path, {}), **data}
            else:
                self.db.data[path] = data.copy()


class Database:
    def __init__(self):
        self.data = {}

    def collection(self, name):
        return Ref(self, name)

    def batch(self):
        return Transaction(self)


@pytest.fixture
def database(monkeypatch):
    db = Database()
    monkeypatch.setattr(ride_store, 'client', lambda: db)
    def transaction(callback):
        tx = Transaction(db)
        result = callback(tx)
        tx.commit()
        return result
    monkeypatch.setattr(ride_store, '_transaction', transaction)
    return db


def mutation(base=0, id='save-1', version='version-1'):
    return RideWrite.model_validate({
        'base_revision': base, 'mutation_id': id,
        'metadata': {'text':'Ride', 'at':1700000000000, 'current_version_id':version,
                     'selected':'shortest', 'chosen':'shortest', 'locked':True},
        'version': {'id':version, 'data':{'points':{'origin':{'lat':42,'lng':-71}},
            'result':{'routes':[{'geometry':{'coordinates':[[-71,42],[-70,43]]}}]}, 'asked':'Quiet roads'}},
        'messages':[{'id':'message-' + version, 'version_id':version, 'order':0, 'lane':'messages',
            'data':{'id':'message-' + version, 'route_version_id':version, 'role':'assistant', 'text':'Advice',
                'recommendations':[{'facts':[['Sunset','18:30']]}], 'steps':[{'scores':[['Time','18:30']], 'live':False}], 'seconds':3}}],
    })


@pytest.mark.parametrize('provider', ['anonymous', 'password', 'google.com'])
def test_profile_merge_keeps_existing_user_data(database, provider):
    claims = {'uid':'owner', 'email':'test@example.invalid', 'firebase':{'sign_in_provider':provider}, 'email_verified':True}
    database.data['users/owner'] = {'custom':'keep'}
    database.data['users/owner/rides/ride-1'] = {'text':'Existing ride'}
    profile = ride_store.sync_user(claims)
    assert profile['is_anonymous'] == (provider == 'anonymous')
    assert database.data['users/owner']['custom'] == 'keep'
    assert database.data['users/owner/rides/ride-1']['text'] == 'Existing ride'


def test_nested_arrays_versions_and_completed_conversation_round_trip(database):
    first = mutation()
    assert ride_store.save_ride('owner', 'ride-1', first) == {'revision':1}
    assert ride_store.save_ride('owner', 'ride-1', first) == {'revision':1}
    ride = ride_store.get_ride('owner', 'ride-1')
    assert ride['result'] == first.version.data['result']
    assert ride['messages'][0]['recommendations'][0]['facts'] == [['Sunset','18:30']]
    assert ride['messages'][0]['seconds'] == 3
    second = mutation(1, 'save-2', 'version-2')
    ride_store.save_ride('owner', 'ride-1', second)
    assert len(ride_store.versions('owner', 'ride-1')['versions']) == 2
    assert ride_store.get_ride('owner', 'ride-1', 'version-1')['version_id'] == 'version-1'
    assert isinstance(database.data['users/owner/rides/ride-1/route_versions/version-1']['payload'], bytes)


def test_a_ride_described_by_a_photo_keeps_its_small_copy(database):
    photo = mutation()
    photo.version.data['asked'] = ''
    photo.version.data['asked_image'] = 'data:image/jpeg;base64,/9j/4AAQ'
    ride_store.save_ride('owner', 'ride-1', photo)
    ride = ride_store.get_ride('owner', 'ride-1')
    assert ride['asked_image'] == 'data:image/jpeg;base64,/9j/4AAQ' and ride['asked'] == ''
    unknown = mutation(1, 'save-2', 'version-2')
    unknown.version.data['photo'] = 'not a field'
    with pytest.raises(Exception) as refused:
        ride_store.save_ride('owner', 'ride-1', unknown)
    assert refused.value.status_code == 422


def test_a_version_keeps_where_it_came_from(database):
    refined = mutation()
    refined.version.data['origin'] = {'kind': 'refine', 'from': 'version-0', 'from_route': 'balanced', 'note': 'more water'}
    ride_store.save_ride('owner', 'ride-1', refined)
    assert ride_store.get_ride('owner', 'ride-1')['origin']['from'] == 'version-0'


def test_stale_updates_and_version_replacement_are_rejected(database):
    ride_store.save_ride('owner', 'ride-1', mutation())
    with pytest.raises(Exception) as stale:
        ride_store.save_ride('owner', 'ride-1', mutation(0, 'save-stale'))
    assert stale.value.status_code == 409
    changed = mutation(1, 'save-rewrite')
    changed.version.data['asked'] = 'Overwrite completed version'
    with pytest.raises(Exception) as immutable:
        ride_store.save_ride('owner', 'ride-1', changed)
    assert immutable.value.status_code == 409
    assert ride_store.get_ride('owner', 'ride-1')['asked'] == 'Quiet roads'


def test_targeted_route_state_update_and_recursive_deletion(database):
    ride_store.save_ride('owner', 'ride-1', mutation())
    update = RideWrite(base_revision=1, mutation_id='select', metadata={'chosen':None, 'locked':False})
    ride_store.save_ride('owner', 'ride-1', update)
    assert not ride_store.get_ride('owner', 'ride-1')['locked']
    ride_store.delete_ride('owner', 'ride-1')
    ride_store.delete_ride('owner', 'ride-1')
    assert not any(path.startswith('users/owner/rides/ride-1/') for path in database.data)
    assert ride_store.list_rides('owner')['rides'] == []
    with pytest.raises(Exception) as deleted:
        ride_store.save_ride('owner', 'ride-1', mutation())
    assert deleted.value.status_code == 410


def test_api_never_accepts_a_client_owner(database):
    client = TestClient(app)
    own = mutation().model_dump()
    response = client.put('/rides/ride-1', json=own)
    assert response.status_code == 200
    assert 'users/route-test-user/rides/ride-1' in database.data
    assert client.put('/rides/ride-2', json={**own, 'uid':'victim'}).status_code == 422
    assert client.get('/rides/../victim').status_code != 200
    app.dependency_overrides[require_user] = lambda: {'uid':'other-user'}
    assert client.get('/rides/ride-1').status_code == 404
    assert client.get('/rides').json()['rides'] == []
    client.delete('/rides/ride-1')
    assert not database.data['users/route-test-user/rides/ride-1'].get('deleted')


def test_size_bounds_and_service_errors(database, monkeypatch):
    with pytest.raises(Exception) as oversized:
        ride_store.pack({'huge':'a' * (ride_store.MAX_RAW + 1)})
    assert oversized.value.status_code == 413
    with pytest.raises(Exception) as invalid:
        ride_store.pack({'value':float('nan')})
    assert invalid.value.status_code == 422
    def denied(*args):
        raise PermissionDenied('private credential details')
    monkeypatch.setattr(ride_store, 'list_rides', denied)
    response = TestClient(app).get('/rides')
    assert response.status_code == 503 and 'private' not in response.text


def test_account_deletion_removes_data_and_blocks_delayed_writes(database):
    ride_store.sync_user({'uid': 'owner', 'email': 'private@example.invalid'})
    ride_store.save_ride('owner', 'ride-1', mutation())
    ride_store.save_ride('other', 'ride-2', mutation())
    assert ride_store.delete_user('owner') == {'deleted': True}
    assert {p: v for p, v in database.data.items() if p.startswith('users/owner')} == {'users/owner': {'deleted': True}}
    assert 'users/other/rides/ride-2' in database.data
    for operation in (lambda: ride_store.save_ride('owner', 'new-ride', mutation()),
                      lambda: ride_store.sync_user({'uid': 'owner'}),
                      lambda: ride_store.get_ride('owner', 'ride-1')):
        with pytest.raises(Exception) as blocked:
            operation()
        assert blocked.value.status_code == 410
    assert ride_store.delete_user('owner') == {'deleted': True}


def test_account_delete_requires_recent_login_and_only_deletes_verified_owner(database):
    import time
    client = TestClient(app)
    database.data['users/victim'] = {'email': 'keep@example.invalid'}
    app.dependency_overrides[require_user] = lambda: {'uid': 'owner', 'auth_time': time.time() - 600}
    assert client.delete('/users/me').status_code == 401
    assert 'users/owner' not in database.data
    app.dependency_overrides[require_user] = lambda: {'uid': 'owner', 'auth_time': time.time()}
    assert client.delete('/users/me').status_code == 200
    assert database.data['users/owner'] == {'deleted': True}
    assert database.data['users/victim']['email'] == 'keep@example.invalid'


@pytest.mark.parametrize("project,database_id", [(None, None), ("firebase-test", "rides-test")])
def test_firestore_client_uses_configured_project_and_database(monkeypatch, project, database_id):
    for key, value in (("FIREBASE_PROJECT_ID", project), ("FIRESTORE_DATABASE_ID", database_id)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    calls = []
    monkeypatch.setattr(ride_store.firestore, "Client", lambda **kwargs: calls.append(kwargs) or object())
    ride_store.client.cache_clear()
    try:
        ride_store.client()
        assert calls == [{"project": project or ride_store.PROJECT, "database": database_id or "(default)"}]
    finally:
        ride_store.client.cache_clear()
