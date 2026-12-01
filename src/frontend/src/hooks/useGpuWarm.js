'use client';
// The GPU warm-up for live demos (the API's gpu_warm.py). Live scores are computed by the GPUs that happen to be up,
// usually one (a new one takes about 40 s to start); warming keeps all of them up, so live scores use them all at once,
// and the server lets them go after 5 minutes without a ride request. Warming needs the demo password.
// The status is read every 15 s while `active` (live scores chosen); `configured` is false where the server has no
// warm-up (local development).
import { useCallback, useEffect, useRef, useState } from 'react';
import DataService from '@/services/DataService';

export default function useGpuWarm(active) {
    const [gpu, setGpu] = useState(null);           // the server's status, and when it was read (at)
    const [now, setNow] = useState(() => Date.now());
    const password = useRef('');                    // the password that warmed them in this tab: turning off needs no retyping

    useEffect(() => {
        if (!active) return undefined;
        let alive = true;
        const load = () => DataService.GpuStatus().then(s => { if (alive) setGpu({ ...s, at: Date.now() }); }).catch(() => {});
        load();
        const poll = setInterval(load, 15000);
        const second = setInterval(() => setNow(Date.now()), 1000);
        return () => { alive = false; clearInterval(poll); clearInterval(second); };
    }, [active]);

    // Rejects with the server's message (wrong password, too many tries) and its status
    const warm = useCallback(async pass => {
        const s = await DataService.GpuWarm(pass);
        password.current = pass;
        setGpu({ ...s, at: Date.now() });
    }, []);

    // Back to the GPUs that happen to be up, at once when they were warmed here; otherwise the server lets them go by
    // itself (5 minutes without a ride request). Never asks for the password.
    const off = useCallback(async () => {
        if (!password.current) return false;
        try {
            const s = await DataService.GpuOff(password.current);
            setGpu({ ...s, at: Date.now() });
            return true;
        } catch {
            return false;
        }
    }, []);

    const on = !!gpu?.on;
    return {
        configured: !!gpu?.configured, on, gpus: gpu?.gpus ?? 6,
        left: on ? Math.max(0, (gpu.off_in_s ?? 0) - Math.floor((now - gpu.at) / 1000)) : 0,
        starting: on && !!gpu.starting && now - gpu.at < 60000,
        warm, off,
    };
}
