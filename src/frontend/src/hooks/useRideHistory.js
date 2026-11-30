'use client';
import { useCallback, useEffect, useMemo, useState } from 'react';
import DataService from '@/services/DataService';
import { useAuth } from '@/components/AuthProvider';
import { createRideWriter } from '@/lib/ride-persistence.mjs';
import { resultSummary } from '@/components/ConversationPanel';

const recent = rides => rides.sort((a, b) => b.at - a.at).slice(0, 20);
export default function useRideHistory(uid) {
    const { registerHistoryFlush } = useAuth();
    const [rides, setRides] = useState([]);
    const [error, setError] = useState('');
    const scope = useMemo(() => new AbortController(), [uid]);
    const writer = useMemo(() => {
        const update = ride => setRides(list => recent([ride, ...list.filter(r => r.id !== ride.id)]));
        return createRideWriter({
            save: (id, body, signal) => DataService.SaveRide(id, body, signal, uid),
            onSubmitted: update,
            onSaved: ride => { update(ride); setError(''); },
            onError: failure => setError(`${failure.message} Your unsaved changes remain on this page. Reopen the ride after a conflict, or keep this page open to retry.`),
        });
    }, [uid]);
    useEffect(() => {
        const unregisterFlush = registerHistoryFlush(() => writer.flush());
        async function load() {
            try {
                const result = await DataService.Rides(scope.signal, uid);
                if (!scope.signal.aborted) setRides(list => writer.hasPending()
                    ? recent([...list, ...result.rides.filter(r => !list.some(local => local.id === r.id))]) : result.rides);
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
        const ride = await DataService.GetRide(id, scope.signal, uid);
        return ride;
    }, [writer, scope, uid]);
    const adoptRide = useCallback(ride => {
        writer.adopt({ ...ride, summary: ride.result ? resultSummary(ride.result) : '' });
        setError('');
    }, [writer]);
    const deleteRide = useCallback(async id => {
        writer.discard(id);
        try {
            await DataService.DeleteRide(id, scope.signal, uid);
            scope.signal.throwIfAborted();
            setRides(list => list.filter(ride => ride.id !== id)); setError('');
        } catch (failure) {
            if (!scope.signal.aborted) setError(failure.message);
        }
    }, [writer, scope, uid]);
    const clearRides = useCallback(async () => {
        writer.discardAll();
        try {
            await DataService.ClearRides(scope.signal, uid);
            scope.signal.throwIfAborted();
            setRides([]); setError('');
        } catch (failure) {
            if (!scope.signal.aborted) setError(failure.message);
        }
    }, [writer, scope, uid]);
    return { rides, saveRide, persistRide, getRide, adoptRide, deleteRide, clearRides, error };
}
