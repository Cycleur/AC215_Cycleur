// Full rides kept in this tab, so a ride opened again (or hovered just before the click) shows at once.
// The ride list on the server stays the truth: a kept ride is used only while
//   - the list still shows the revision and time it was read at (a change from another device moves them),
//   - nothing was changed here since it was read (`invalidate`, on every save from this page),
//   - no advisor turn on it may still be writing (`hold` ... `release`): its messages do not move the revision.
export function createRideCache(fetchRide, { size = 8, now = () => Date.now() } = {}) {
    const entries = new Map();     // id -> {ride, revision, at}, least recently used first
    const loading = new Map();     // id -> {promise, epoch}
    const epochs = new Map();      // id -> count of changes made here; a read started before a change is not kept
    const holds = new Map();       // id -> time until which nothing read is kept
    const epoch = id => epochs.get(id) || 0;
    const held = id => (holds.get(id) || 0) > now();

    function keep(id, ride) {
        entries.delete(id);
        entries.set(id, { ride, revision: ride.revision, at: ride.at });
        while (entries.size > size) entries.delete(entries.keys().next().value);
    }

    return {
        // The kept ride for this list row, or null when there is none or it may be out of date
        get(summary) {
            const entry = entries.get(summary.id);
            if (!entry || held(summary.id) || entry.revision !== summary.revision || entry.at !== summary.at) return null;
            entries.delete(summary.id);
            entries.set(summary.id, entry);
            return entry.ride;
        },
        // Read the ride, sharing a read already under way; it is kept if nothing changed meanwhile
        load(id, signal) {
            const started = epoch(id);
            const running = loading.get(id);
            if (running && running.epoch === started) return running.promise;
            const promise = fetchRide(id, signal).then(ride => {
                if (epoch(id) === started && !held(id)) keep(id, ride);
                return ride;
            });
            loading.set(id, { promise, epoch: started });
            promise.finally(() => { if (loading.get(id)?.promise === promise) loading.delete(id); }).catch(() => {});
            return promise;
        },
        invalidate(id) {
            epochs.set(id, epoch(id) + 1);
            entries.delete(id);
        },
        hold(id, ms) {
            holds.set(id, now() + ms);
            this.invalidate(id);
        },
        release(id) {
            holds.delete(id);
            this.invalidate(id);
        },
        clear() {
            for (const id of new Set([...entries.keys(), ...loading.keys()])) epochs.set(id, epoch(id) + 1);
            entries.clear();
        },
    };
}
