'use client';
// Reports a page and the seconds it was actually on screen. Counting starts with consent, never before it.
import { useEffect } from 'react';
import { usePrivacy } from '@/components/PrivacyProvider';
import { track } from '@/lib/analytics';

export default function usePageEngagement(page) {
    const on = usePrivacy()?.analyticsOn;
    useEffect(() => {
        if (!on) return;
        let since = document.visibilityState === 'visible' ? performance.now() : null;
        const report = () => {
            const seconds = since === null ? 0 : (performance.now() - since) / 1000;
            since = null;
            if (seconds >= 1) track('page_engagement', { page, seconds });
        };
        const change = () => { if (document.visibilityState === 'visible') since ??= performance.now(); else report(); };
        track('page_view', { page });
        document.addEventListener('visibilitychange', change);
        window.addEventListener('pagehide', report);
        return () => {
            document.removeEventListener('visibilitychange', change);
            window.removeEventListener('pagehide', report);
            report();
        };
    }, [page, on]);
}
