'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import DataService from '@/services/DataService';
import { useAuth } from '@/components/AuthProvider';
import { createRideWriter } from '@/lib/ride-persistence.mjs';
import { createRideCache } from '@/lib/ride-cache.mjs';
import { track } from '@/lib/analytics';
import { rideShape } from '@/lib/analytics-events.mjs';
import { resultSummary } from '@/components/ConversationPanel';

const recent = rides => rides.sort((a, b) => b.at - a.at).slice(0, 20);
const PREFETCH_REST_MS = 120;   // how long the pointer rests on a ride before it is read ahead
export default function useRideHistory(uid) {
    const { registerHistoryFlush } = useAuth();
    const [rides, setRides] = useState([]);
    const [error, setError] = useState('');
    const [loaded, setLoaded] = useState(false);              // the list has been read once (an empty list is really empty)
    const scope = useMemo(() => new AbortController(), [uid]);
    // Rides already read in this tab (lib/ride-cache.mjs): opening one again does not wait for the API
    const cache = useMemo(() => createRideCache((id, signal) => DataService.GetRide(id, signal, uid)), [uid]);
    const writer = useMemo(() => {
        const update = ride => { cache.invalidate(ride.id); setRides(list => recent([ride, ...list.filter(r => r.id !== ride.id)])); };
        return createRideWriter({
            save: (id, body, signal) => DataService.SaveRide(id, body, signal, uid),
            onSubmitted: update,
            onSaved: (ride, version) => {
                update(ride); setError('');
                if (version) track('route_save', { stage: version.result ? 'scenic' : 'shortest', ...rideShape(version.points) });
            },
            onError: failure => setError(`${failure.message} Your unsaved changes remain on this page. Reopen the ride after a conflict, or keep this page open to retry.`),
        });
    }, [uid, cache]);
    useEffect(() => {
        const unregisterFlush = registerHistoryFlush(() => writer.flush());
        async function load() {
            try {
                const result = await DataService.Rides(scope.signal, uid);
                if (!scope.signal.aborted) setRides(list => writer.hasPending()
                    ? recent([...list, ...result.rides.filter(r => !list.some(local => local.id === r.id))]) : result.rides);
                if (!scope.signal.aborted) setLoaded(true);
            } catch (failure) { if (!scope.signal.aborted) setError(failure.message); }
        }
        load();
        const focus = () => { if (!writer.hasPending()) load(); };
        window.addEventListener('focus', focus);
        return () => { unregisterFlush(); scope.abort(); writer.cancel(); window.removeEventListener('focus', focus); };
    }, [scope, writer, uid, registerHistoryFlush]);
    const saveRide = useCallback(ride => writer.submit(ride), [writer]);
    const persistRide = useCallback(async ride => {
        scope.signal.throwIfAborted();
        writer.submit(ride);
        await writer.flush();
        scope.signal.throwIfAborted();
    }, [writer, scope]);
    const getRide = useCallback(async id => {
        // A conflict must be resolved by loading the server record, never overwriting it.
        await writer.flush().catch(() => {});
        scope.signal.throwIfAborted();
        return cache.load(id, scope.signal);
    }, [writer, scope, cache]);
    // The ride for this list row if it was read here and is still current; never while a save of it is waiting
    const cachedRide = useCallback(summary => (writer.pending(summary.id) ? null : cache.get(summary)), [writer, cache]);
    // Start reading a ride the pointer rests on, so the click finds it ready; null: the pointer left.
    // Passing over the list reads nothing: only a ride rested on for PREFETCH_REST_MS is read.
    const resting = useRef(0);
    const prefetchRide = useCallback(summary => {
        clearTimeout(resting.current);
        if (!summary) return;
        resting.current = setTimeout(() => {
            if (scope.signal.aborted || writer.pending(summary.id) || cache.get(summary)) return;
            cache.load(summary.id, scope.signal).catch(() => {});
        }, PREFETCH_REST_MS);
    }, [writer, scope, cache]);
    useEffect(() => () => clearTimeout(resting.current), []);
    // An advisor turn writes the ride's messages without moving its revision: keep nothing read of it until the turn
    // is over (`release`), or for `ms` if the page stops waiting for it
    const holdRide = useCallback((id, ms) => cache.hold(id, ms), [cache]);
    const releaseRide = useCallback(id => cache.release(id), [cache]);
    const adoptRide = useCallback(ride => {
        writer.adopt({ ...ride, summary: ride.result ? resultSummary(ride.result) : '' });
        setError('');
    }, [writer]);
    const deleteRide = useCallback(async id => {
        writer.discard(id);
        cache.invalidate(id);
        try {
            await DataService.DeleteRide(id, scope.signal, uid);
            scope.signal.throwIfAborted();
            setRides(list => list.filter(ride => ride.id !== id)); setError('');
        } catch (failure) {
            if (!scope.signal.aborted) setError(failure.message);
        }
    }, [writer, scope, uid, cache]);
    const clearRides = useCallback(async () => {
        writer.discardAll();
        cache.clear();
        try {
            await DataService.ClearRides(scope.signal, uid);
            scope.signal.throwIfAborted();
            setRides([]); setError('');
        } catch (failure) {
            if (!scope.signal.aborted) setError(failure.message);
        }
    }, [writer, scope, uid, cache]);
    return { rides, loaded, saveRide, persistRide, getRide, cachedRide, prefetchRide, holdRide, releaseRide, adoptRide, deleteRide, clearRides, error };
}
