import { firebaseAuth } from '@/lib/firebase';
import { sessionFetch } from '@/lib/auth-session.mjs';
import { readNdjson } from '@/lib/ndjson.mjs';

// Browser requests stay on the frontend origin; Next.js authenticates to the private API.
const BASE_API_URL = '/api';
const authFetch = (input, options, expectedUid) => {
    const user = firebaseAuth().currentUser;
    if (expectedUid && user?.uid !== expectedUid) return Promise.reject(new DOMException('Account changed', 'AbortError'));
    return sessionFetch(user, input, options);
};

async function historyRequest(path, method, body, signal, expectedUid) {
    const response = await authFetch(BASE_API_URL + path, { method, signal,
        headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) }, expectedUid);
    const result = await response.json();
    signal?.throwIfAborted();
    if (!response.ok) {
        const error = new Error(typeof result.detail === 'string' ? result.detail : 'Could not save or load ride history.');
        error.status = response.status;
        throw error;
    }
    return result;
}

async function request(path, body) {
    const response = await authFetch(BASE_API_URL + path, body === undefined ? undefined : {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`API ${path} failed: ${response.status}`);
    return response.json();
}

// POST JSON and return the response; a failure becomes an Error carrying the API's message in `message` and the HTTP code in `status`
async function post(path, body, signal) {
    const response = await authFetch(BASE_API_URL + path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
    });
    if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        const error = new Error(typeof detail.detail === 'string' ? detail.detail : `Request failed (${response.status})`);
        error.status = response.status;
        throw error;
    }
    return response;
}

const DataService = {
    // {login_deleted}: false when the browser still has to delete the Firebase login
    DeleteAccountData: expectedUid => historyRequest('/users/me', 'DELETE', undefined, undefined, expectedUid),
    SyncUser: expectedUid => historyRequest('/users/me', 'PUT', {}, undefined, expectedUid),
    // Remembered riding habits. Remember names a question: the server keeps what its answer proposed.
    Memories: (signal, expectedUid) => historyRequest('/users/me/memories', 'GET', undefined, signal, expectedUid),
    Remember: (turnId, rideId, expectedUid) => historyRequest('/users/me/memories/' + encodeURIComponent(turnId), 'PUT', { ride_id: rideId }, undefined, expectedUid),
    Forget: (id, expectedUid) => historyRequest('/users/me/memories/' + encodeURIComponent(id), 'DELETE', undefined, undefined, expectedUid),
    ForgetAll: expectedUid => historyRequest('/users/me/memories', 'DELETE', undefined, undefined, expectedUid),
    // Privacy & Data: {policy_version, analytics: {status, decided_at, analytics_id}, research}
    Privacy: (signal, expectedUid) => historyRequest('/users/me/privacy', 'GET', undefined, signal, expectedUid),
    SetConsent: (analytics, policyVersion, expectedUid) => historyRequest('/users/me/privacy', 'PUT',
        { analytics, policy_version: policyVersion }, undefined, expectedUid),
    // Everything stored about the rider, as a JSON file. A download cut short rejects instead of giving half a file.
    ExportData: async expectedUid => {
        const response = await authFetch(BASE_API_URL + '/users/me/export', {}, expectedUid);
        if (response.ok) return response.blob();
        const result = await response.json().catch(() => ({}));
        throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not prepare your data. Please try again.');
    },
    // The profile picture chosen in the app: {avatar: data URL or null}
    Avatar: (signal, expectedUid) => historyRequest('/users/me/avatar', 'GET', undefined, signal, expectedUid),
    SetAvatar: (image, expectedUid) => historyRequest('/users/me/avatar', 'PUT', { image }, undefined, expectedUid),
    RemoveAvatar: expectedUid => historyRequest('/users/me/avatar', 'DELETE', undefined, undefined, expectedUid),
    Rides: (signal, expectedUid) => historyRequest('/rides', 'GET', undefined, signal, expectedUid),
    GetRide: (id, signal, expectedUid) => historyRequest('/rides/' + encodeURIComponent(id), 'GET', undefined, signal, expectedUid),
    // One saved version of a ride (its routes, scores and the route chosen in it), its conversation as `messages`
    GetRideVersion: (id, versionId, signal, expectedUid) => historyRequest(`/rides/${encodeURIComponent(id)}?version_id=${encodeURIComponent(versionId)}`,
        'GET', undefined, signal, expectedUid),
    SaveRide: (id, body, signal, expectedUid) => historyRequest('/rides/' + encodeURIComponent(id), 'PUT', body, signal, expectedUid),
    DeleteRide: (id, signal, expectedUid) => historyRequest('/rides/' + encodeURIComponent(id), 'DELETE', undefined, signal, expectedUid),
    ClearRides: (signal, expectedUid) => historyRequest('/rides', 'DELETE', undefined, signal, expectedUid),
    RagChat: async (question) => {
        const response = await authFetch('/api/rag/chat', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ question }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'The assistant could not answer. Please try again.');
        return result;
    },
    // Ask the ride advisor about the chosen route. onEvent gets each `step`; resolves with the `answer` event and
    // rejects on an `error` event or a stream that ends without an answer.
    AgentChat: async (body, onEvent, signal) => {
        const response = await post('/advisor/chat', body, signal);
        let answer = null;
        for await (const event of readNdjson(response.body)) {
            if (event.type === 'error') throw new Error(event.detail);
            if (event.type === 'answer') answer = event;
            else onEvent(event);
        }
        if (!answer) throw new Error('No answer came back. Please try again.');
        return answer;
    },
    // Places matching what has been typed, in the regions of `area` ({regionIds, near}: searchArea in lib/areas.mjs), those
    // near `near` first: {places, source}, source the service that answered ('google' or 'tomtom'), for the credit under
    // the list
    Geocode: async (q, { regionIds, near }, signal) => {
        const body = { q, region_id: regionIds[0], ...(regionIds.length > 1 && { region_ids: regionIds }),
            ...(near && { near: { lat: near.lat, lon: near.lng } }) };
        const { places, source } = await (await post('/geocode', body, signal)).json();
        return { places, source };
    },
    // The name of a point tapped on the map ({lat, lng}): {name, detail}, name null where nothing near it is named
    PlaceName: async (point, signal) => (await post('/geocode/reverse', { lat: point.lat, lon: point.lng }, signal)).json(),
    // The street photo nearest to each place ({lat, lon}), in order; null where there is none. Rejects with status 503 where
    // photos are not set up or Mapillary is down.
    StreetPhotos: async (places, signal) => (await (await post('/street-photos', { places }, signal)).json()).photos,
    // The photos around one in its Mapillary sequence, for stepping along the street: {sequence_id, total, start, index,
    // images: [{id, at, lat, lon, compass, captured_at, is_pano, thumb, large, pano, creator, link}]}. pano is the full
    // 2048 px panorama, null for a flat photo.
    StreetSequence: (imageId, around, signal) => historyRequest(`/street-photos/${encodeURIComponent(imageId)}/sequence?around=${around}`, 'GET', undefined, signal),
    // Score the places around two points before the ride is described. onEvent gets {type: 'progress', done, total}; an
    // `error` event rejects. Planning works without it, it just has to score then.
    Prescore: async (body, onEvent, signal) => {
        const response = await post('/route/prescore', body, signal);
        for await (const event of readNdjson(response.body)) {
            if (event.type === 'error') throw new Error(event.detail);
            onEvent(event);
        }
    },
    // Route calculation stays in the backend; the map only displays returned results.
    Route: (body) => request('/route', body),
    // The shortest route and the cells that will be predicted, instantly (no text needed)
    RoutePlan: async (body, signal) => (await post('/route/plan', body, signal)).json(),
    // Plan routes for a text and report progress: onEvent(event) is called for every event of the stream
    // (start, preference, cells, result); rejects if the stream reports an error.
    RouteStream: async (body, onEvent, signal) => {
        const response = await post('/route/stream', body, signal);
        for await (const event of readNdjson(response.body)) {
            if (event.type === 'error') throw new Error(event.detail);
            onEvent(event);
        }
    },
    // A message after a route was chosen; resolves with {understood, cells, result}. With understood.intent 'question'
    // nothing else comes and the advisor should be asked; with 'refine', result holds the changed routes. An `error` event
    // rejects with its status and code, such as 409 scores_expired once the ride's live scores are no longer kept.
    RouteRefine: async (body, onEvent, signal) => {
        const response = await post('/route/refine', body, signal);
        const out = { understood: null, cells: null, result: null };
        for await (const event of readNdjson(response.body)) {
            if (event.type === 'error') throw Object.assign(new Error(event.detail), { status: event.status, code: event.code });
            if (event.type === 'understood') out.understood = event;
            else if (event.type === 'cells') out.cells = event.values;
            else if (event.type === 'result') out.result = event;
            onEvent(event);
        }
        return out;
    },
    // The areas we cover: [{region_id, name, bbox: [west, south, east, north], timezone}]
    Regions: async () => (await request('/regions')).regions,
    // What this deployment offers: {live_scores} (false on GKE: precomputed scores only). Needs no sign-in.
    Config: async () => (await fetch(BASE_API_URL + '/config', { cache: 'no-store' })).json(),
    // Warm GPUs for live scores: {configured, on, gpus, starting, off_in_s, ...}; warming and turning off need the password
    GpuStatus: () => request('/gpu'),
    GpuWarm: async (password) => (await post('/gpu/warm', { password })).json(),
    GpuOff: async (password) => (await post('/gpu/off', { password })).json(),
    // Presentation mode (Help): area = {region_id, lon, lat} of the middle of the map, whose roads and scores are warmed
    ShowcaseStatus: () => request('/showcase'),
    ShowcaseOn: async (area) => (await post('/showcase/on', area)).json(),
    ShowcaseOff: async () => (await post('/showcase/off', {})).json(),
};

export default DataService;
