'use client';
// Presentation mode (Help › Presentation mode; the API's showcase.py): one press warms every service but the GPUs (the
// areas, the roads and scores around the middle of the map, the knowledge base) and keeps them warm for 3 hours. The GPUs
// stay with Live scores › 6 GPUs. Used by the open Help menu: the status is read when it opens and every 30 s while open.
import { useCallback, useEffect, useState } from 'react';
import DataService from '@/services/DataService';

export default function useShowcase() {
    const [state, setState] = useState(null);       // the server's status, and when it was read (at)
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [now, setNow] = useState(() => Date.now());

    useEffect(() => {
        let alive = true;
        const load = () => DataService.ShowcaseStatus().then(s => { if (alive) setState({ ...s, at: Date.now() }); }).catch(() => {});
        load();
        const poll = setInterval(load, 30000);
        const second = setInterval(() => setNow(Date.now()), 1000);
        return () => { alive = false; clearInterval(poll); clearInterval(second); };
    }, []);

    // area: {region_id, lon, lat} or {} (the map shows no area). Takes up to about half a minute (the knowledge base starts)
    const turnOn = useCallback(async area => {
        setBusy(true);
        setError('');
        try {
            const s = await DataService.ShowcaseOn(area);
            setState({ ...s, at: Date.now() });
        } catch (e) {
            setError(e.message || 'Could not turn it on. Please try again.');
        } finally {
            setBusy(false);
        }
    }, []);

    const turnOff = useCallback(async () => {
        setBusy(true);
        setError('');
        try {
            const s = await DataService.ShowcaseOff();
            setState({ ...s, at: Date.now() });
        } catch (e) {
            setError(e.message || 'Could not turn it off. Please try again.');
        } finally {
            setBusy(false);
        }
    }, []);

    const on = !!state?.on;
    return {
        known: !!state, on, busy, error, steps: on ? state.steps || [] : [],
        warming: busy || !!state?.warming,
        left: on ? Math.max(0, (state.off_in_s ?? 0) - Math.floor((now - state.at) / 1000)) : 0,
        turnOn, turnOff,
    };
}
