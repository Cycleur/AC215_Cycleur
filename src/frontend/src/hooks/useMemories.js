'use client';
// The riding habits the rider asked the advisor to remember. They live on the server, with the account.
import { useCallback, useEffect, useState } from 'react';
import DataService from '@/services/DataService';

export default function useMemories(uid) {
    const [memories, setMemories] = useState([]);
    const [error, setError] = useState('');

    useEffect(() => {
        const abort = new AbortController();
        const load = () => DataService.Memories(abort.signal, uid)
            .then(result => { setMemories(result.memories); setError(''); })
            .catch(() => { if (!abort.signal.aborted) setError('Could not load what is remembered.'); });
        load();
        window.addEventListener('focus', load);
        return () => { abort.abort(); window.removeEventListener('focus', load); };
    }, [uid]);

    // Every change answers with the whole list. A failure is thrown, for the caller to show next to its button.
    const apply = useCallback(async change => {
        const result = await change;
        setMemories(result.memories);
        setError('');
    }, []);
    const remember = useCallback((turnId, rideId) => apply(DataService.Remember(turnId, rideId, uid)), [apply, uid]);
    const forget = useCallback(id => apply(DataService.Forget(id, uid)), [apply, uid]);
    const forgetAll = useCallback(() => apply(DataService.ForgetAll(uid)), [apply, uid]);

    return { memories, error, remember, forget, forgetAll };
}
