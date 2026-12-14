'use client';
// The GPU switch for live demos (the API's gpu_warm.py): on, all 6 GPUs stay up, so live scores use them all at once,
// and the server lets them go 1.5 hours after they were turned on (or when turned off). Only the switch turns them off:
// changing the scores keeps them on. Turning on (and off from another tab) needs the demo password.
// The status is read once where the deployment has live scores (`enabled`), then every 15 s while `watching` (live
// scores chosen) or while on; `configured` is false where the server has no switch (local development).
import { useCallback, useEffect, useRef, useState } from 'react';
import DataService from '@/services/DataService';

export default function useGpuWarm(enabled, watching) {
    const [gpu, setGpu] = useState(null);           // the server's status, and when it was read (at)
    const [now, setNow] = useState(() => Date.now());
    const password = useRef('');                    // the password that turned them on in this tab: turning off needs no retyping
    const on = !!gpu?.on;

    const refresh = useCallback(() => DataService.GpuStatus().then(s => setGpu({ ...s, at: Date.now() })).catch(() => {}), []);
    useEffect(() => { if (enabled) refresh(); }, [enabled, refresh]);
    useEffect(() => {
        if (!enabled || !(watching || on)) return undefined;
        const poll = setInterval(refresh, 15000);
        const second = setInterval(() => setNow(Date.now()), 1000);
        return () => { clearInterval(poll); clearInterval(second); };
    }, [enabled, watching, on, refresh]);

    // Rejects with the server's message (wrong password, too many tries) and its status
    const warm = useCallback(async pass => {
        const s = await DataService.GpuWarm(pass);
        password.current = pass;
        setGpu({ ...s, at: Date.now() });
    }, []);

    // Off at once. With no password (none typed in this tab) it rejects with need: 'password', so the page asks for one.
    const off = useCallback(async pass => {
        const use = pass || password.current;
        if (!use) throw Object.assign(new Error('Password needed'), { need: 'password' });
        const s = await DataService.GpuOff(use);
        password.current = use;
        setGpu({ ...s, at: Date.now() });
    }, []);

    return {
        configured: !!gpu?.configured, on, gpus: gpu?.gpus ?? 6,
        left: on ? Math.max(0, (gpu.off_in_s ?? 0) - Math.floor((now - gpu.at) / 1000)) : 0,
        starting: on && !!gpu.starting && now - gpu.at < 60000,
        warm, off, refresh,
    };
}
