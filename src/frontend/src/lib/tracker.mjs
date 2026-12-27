// The state behind lib/analytics.js, without Firebase so it can be tested. Off until start(); while off, events are dropped,
// never kept for later. load() must not contact anyone: it only fetches the app's own code, and returns {begin, send, end} or null.
import { sanitize } from './analytics-events.mjs';

const ID = /^[a-f0-9]{32}$/;       // api/privacy_store.py: random hex. Anything else (a uid, an email) is refused.
const MAX_WAITING = 50;

export function createTracker(load) {
    let running = null;            // the analytics ID events are being sent for
    let pageId = null;             // the first ID used since the page loaded
    let sdk = null;
    let waiting = [];              // events since start(), while the SDK's code loads
    let turn = 0;                  // a stop() while loading must win

    function stop() {
        if (!running) return;
        turn += 1;
        running = null;
        waiting = [];
        sdk?.end();
        sdk = null;
    }

    async function start(id) {
        if (!ID.test(id || '')) { stop(); return; }
        if (running === id) return;
        stop();
        // Google's script keeps its own browser ID in memory. A second analytics ID on the same page (another account, or
        // consent given again) would be joined to the first by it, so that one starts with the next page load.
        if (pageId && pageId !== id) return;
        running = id;
        const mine = ++turn;
        let loaded = null;
        try { loaded = await load(); } catch { /* blocked or offline: analytics never disturb the app */ }
        if (mine !== turn) return;
        if (!loaded) { running = null; waiting = []; return; }
        pageId = id;
        try {
            loaded.begin(id);
            sdk = loaded;
            for (const [name, params] of waiting) sdk.send(name, params);
        } catch { stop(); }
        waiting = [];
    }

    function track(name, params) {
        if (!running) return;
        const kept = sanitize(name, params);
        if (!kept) return;
        if (!sdk) { if (waiting.length < MAX_WAITING) waiting.push([name, kept]); return; }
        try { sdk.send(name, kept); } catch { /* as above */ }
    }

    return { start, stop, track };
}
