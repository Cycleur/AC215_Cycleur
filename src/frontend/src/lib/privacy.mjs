// Rules for the rider's analytics choice, shared by PrivacyProvider and Settings. The API keeps the choice (api/privacy_store.py).
export const POLICY_VERSION = '2026-12-26';     // same as POLICY_VERSION in api/privacy_store.py; a test compares them

// Set while a "no" could not be saved: this browser stays off, and it is sent again later.
export const offKey = uid => `cycleur-analytics-off:${uid}`;

// The analytics ID to use, or null: only for a yes to the policy this page shows, and never against a "no" from this browser
export function allowedId(privacy, off = false) {
    const { status, analytics_id: id } = privacy?.analytics || {};
    return !off && status === 'granted' && privacy.policy_version === POLICY_VERSION && id ? id : null;
}

// Ask only once it is known that this rider has not answered
export const shouldAsk = (privacy, off = false) => !off && privacy?.analytics?.status === 'unset';

const day = at => new Date(at).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });

export function choiceWords(privacy, off = false) {
    const { status, decided_at: at } = privacy?.analytics || {};
    if (off) return 'Off in this browser. This has not been saved to your account yet; it is sent again when you come back.';
    if (!status) return 'Off until your choice has loaded.';
    if (status === 'unset') return 'Off. You have not chosen yet.';
    const verb = { granted: 'Allowed', denied: 'Declined', withdrawn: 'Turned off' }[status];
    return `${verb} on ${day(at)}, policy version ${privacy.policy_version}.`;
}

// How deleting what was collected before a withdrawal is going (api/erasure.py), or null
export function erasureWords(privacy) {
    const { status, completed_at: at } = privacy?.analytics?.erasure || {};
    return {
        pending: 'What was collected under your old ID is queued for deletion. This usually takes a few days.',
        failed: 'Deleting what was collected under your old ID has not worked yet. It is tried again automatically.',
        completed: `What was collected under your old ID was deleted from our records on ${at && day(at)}. Google has accepted the request too and can take about two months to finish.`,
    }[status] || null;
}
