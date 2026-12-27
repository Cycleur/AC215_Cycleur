// Convert the existing ride shape into a metadata update, one immutable route version,
// and stable route summary records. No localStorage data enters this path.
const copy = value => JSON.parse(JSON.stringify(value));
export const fingerprint = value => JSON.stringify(value);
export function describeRide(ride) {
    const versionId = ride.version_id;
    const metadata = copy({ text: ride.text.slice(0, 2000), at: ride.at, points: ride.points,
        asked: ride.asked, selected: ride.selected, chosen: ride.chosen, locked: ride.locked,
        current_version_id: versionId });
    const data = copy(Object.fromEntries(['points', 'plan', 'result', 'values', 'understood', 'expand', 'thinking', 'asked', 'progress']
        .map(key => [key, ride[key] ?? null])));
    // the photo the ride was described with, only when there is one: a version without it stays byte for byte as it was
    // saved before photos existed (saved versions are compared by their hash)
    if (ride.asked_image) data.asked_image = ride.asked_image;
    // ... and where the version came from (lib/versions.mjs), likewise only when known
    if (ride.origin) data.origin = ride.origin;
    const records = [];
    function append(items, lane) {
        for (const original of items) {
            if (original.error) continue;
            const message = copy({ ...original, route_version_id: original.route_version_id || versionId });
            records.push({ id: message.id, version_id: message.route_version_id, order: records.length, lane, data: message });
        }
    }
    const route = [];
    if (ride.asked || ride.asked_image) route.push({ id: `${versionId}-question`, role: 'user', text: ride.asked || '',
        ...(ride.asked_image ? { image: ride.asked_image } : {}) });
    if (ride.result && ride.summary) route.push({ id: `${versionId}-result`, role: 'assistant', text: ride.summary,
        ...(ride.origin ? { origin: ride.origin } : {}) });
    append(route, 'route');
    // What the app answered itself to a message after a route was chosen (the route could not be changed), and that message;
    // the advisor's turns are saved by the API
    append((ride.messages || []).filter(m => m.note || m.noted), 'messages');
    return { id: ride.id, metadata, version: { id: versionId, data }, messages: records };
}

// Serialize each ride's writes. Retrying the same operation keeps its mutation ID;
// versions cannot be dropped when a newer completed plan is queued behind them.
export function createRideWriter({ save, onSubmitted = () => {}, onSaved = () => {}, onError = () => {},
    delay = 250, retryDelay = 3000, newId = () => globalThis.crypto?.randomUUID?.() || `save-${Date.now()}-${Math.random().toString(36).slice(2)}` }) {
    const states = new Map();
    let cancelled = false;
    function state(id) {
        if (!states.has(id)) states.set(id, { id, revision: 0, metadata: '', versions: new Map(), messages: new Map(),
            jobs: [], operation: null, timer: null, running: null, abort: new AbortController(), discarded: false });
        return states.get(id);
    }
    function difference(s, job) {
        const desc = job.desc;
        const version = s.versions.get(desc.version.id) === fingerprint(desc.version.data) ? undefined : desc.version;
        const dirty = desc.messages.filter(m => s.messages.get(m.id) !== fingerprint(m));
        if (!version && !dirty.length && s.metadata === fingerprint(desc.metadata)) return null;
        // Bound transaction batches, including large source records.
        const messages = [];
        let bytes = 0;
        for (const message of dirty) {
            const size = new TextEncoder().encode(fingerprint(message)).length;
            if (messages.length && (messages.length >= 25 || bytes + size > 500_000)) break;
            messages.push(message); bytes += size;
        }
        return { base_revision: s.revision, mutation_id: newId(), metadata: desc.metadata, version, messages };
    }
    function schedule(s, wait) {
        clearTimeout(s.timer);
        if (!cancelled && !s.discarded) s.timer = setTimeout(() => { run(s).catch(() => {}); }, wait);
    }
    function run(s) {
        if (s.running) return s.running;
        if (cancelled || s.discarded) return Promise.resolve();
        s.running = (async () => {
            while (s.jobs.length && !cancelled && !s.discarded) {
                const job = s.jobs[0];
                const operation = s.operation || difference(s, job);
                if (!operation) { s.jobs.shift(); continue; }
                s.operation = operation;
                try {
                    const result = await save(s.id, operation, s.abort.signal);
                    if (cancelled || s.discarded) return;
                    s.revision = result.revision;
                    s.metadata = fingerprint(operation.metadata);
                    if (operation.version) s.versions.set(operation.version.id, fingerprint(operation.version.data));
                    for (const message of operation.messages) s.messages.set(message.id, fingerprint(message));
                    s.operation = null;
                    // the second argument: the route version this save added, if it added one
                    onSaved({ id: s.id, ...operation.metadata, revision: result.revision }, operation.version?.data);
                } catch (error) {
                    if (cancelled || s.discarded || error.name === 'AbortError') return;
                    onError(error);
                    if (!error.status || error.status >= 500 || error.status === 429) schedule(s, retryDelay);
                    throw error;
                }
            }
        })().finally(() => { s.running = null; });
        return s.running;
    }
    function discard(id) {
        const s = states.get(id);
        if (s) { s.discarded = true; clearTimeout(s.timer); s.abort.abort(); states.delete(id); }
    }
    return {
        submit(ride) {
            if (cancelled) return;
            const s = state(ride.id), desc = describeRide(ride), last = s.jobs.at(-1);
            if (last && last !== s.jobs[0] && last.desc.version.id === desc.version.id) last.desc = desc;
            else if (last && !s.running && !s.operation && last.desc.version.id === desc.version.id) last.desc = desc;
            else s.jobs.push({ desc });
            onSubmitted({ id: ride.id, ...desc.metadata, revision: s.revision });
            schedule(s, delay);
        },
        adopt(ride) {
            discard(ride.id);
            const s = state(ride.id), desc = describeRide(ride);
            s.revision = ride.revision;
            s.metadata = fingerprint(desc.metadata);
            s.versions.set(desc.version.id, fingerprint(desc.version.data));
            for (const message of desc.messages) s.messages.set(message.id, fingerprint(message));
        },
        flush: () => Promise.all([...states.values()].map(s => { clearTimeout(s.timer); return run(s); })),
        hasPending: () => [...states.values()].some(s => s.jobs.length),
        pending: id => !!states.get(id)?.jobs.length,
        discard,
        discardAll() { for (const id of states.keys()) discard(id); },
        cancel() { cancelled = true; for (const id of states.keys()) discard(id); },
    };
}
