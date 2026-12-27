// The one place the app talks to Firebase Analytics. Components call track(); components/PrivacyProvider.jsx alone starts and
// stops it, from the consent stored by the API. What may be sent: lib/analytics-events.mjs.
import { firebaseApp } from './firebase';
import { applyTagSettings, forgetId } from './tag-settings.mjs';
import { createTracker } from './tracker.mjs';

const MEASUREMENT_ID = process.env.NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID;

function clearCookies() {
    const parts = location.hostname.split('.');
    const domains = ['', ...parts.map((_, i) => `; domain=.${parts.slice(i).join('.')}`)];
    for (const cookie of document.cookie.split(';')) {
        const name = cookie.split('=')[0].trim();
        if (/^_ga(_|$)/.test(name)) for (const domain of domains) document.cookie = `${name}=; path=/; max-age=0${domain}`;
    }
}

// Loads Firebase's code, which is not part of the page before consent. Google is first contacted in begin().
async function load() {
    if (!MEASUREMENT_ID) return null;          // not set up for this deployment: consent is still asked for and kept
    const [ga, installations] = await Promise.all([import('firebase/analytics'), import('firebase/installations')]);
    if (!await ga.isSupported()) return null;
    let analytics;
    return {
        begin(id) {
            ga.setConsent({ analytics_storage: 'granted', ad_storage: 'denied', ad_user_data: 'denied', ad_personalization: 'denied' });
            const config = applyTagSettings(window, id);        // before Google's script is asked for
            analytics = ga.initializeAnalytics(firebaseApp(), { config });
            ga.setAnalyticsCollectionEnabled(analytics, true);
        },
        send: (name, params) => ga.logEvent(analytics, name, params),
        end() {
            ga.setAnalyticsCollectionEnabled(analytics, false);
            forgetId(window);
            clearCookies();
            // Firebase's own ID for this browser, which would otherwise outlive the consent
            installations.deleteInstallations(installations.getInstallations(firebaseApp())).catch(() => {});
        },
    };
}

export const analytics = createTracker(load);
export const track = analytics.track;

// For work that takes a while: the returned finish(outcome, more) sends the event once, with the seconds since now
export function timed(name, params) {
    const started = performance.now();
    let sent = false;
    return (outcome, more = {}) => {
        if (sent) return;
        sent = true;
        track(name, { ...params, ...more, outcome, seconds: (performance.now() - started) / 1000 });
    };
}
