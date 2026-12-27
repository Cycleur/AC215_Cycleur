'use client';
// Asks once whether optional analytics may run. The two answers look alike, and the app works the same either way.
import { useCallback, useState } from 'react';
import LegalDialog from './LegalDialog';

export default function ConsentBanner({ onChoose }) {
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [policy, setPolicy] = useState(false);
    const closePolicy = useCallback(() => setPolicy(false), []);
    async function answer(allow) {
        setBusy(true); setError('');
        try { await onChoose(allow); }
        catch (failure) { if (failure.name !== 'AbortError') setError(failure.message || 'Could not save your choice. Please try again.'); }
        finally { setBusy(false); }
    }
    return (
        <>
            <section className="consent" role="region" aria-labelledby="consent-title">
                <h2 id="consent-title">Help improve Cycleur?</h2>
                <p>With your permission, Google Analytics records which features you use and whether they work, under a random ID, and we
                    record how much computing your requests use. Never your places, routes, photos or conversations. You can change this at any time in Settings › Privacy &amp; Data.{' '}
                    <button type="button" className="consent-link" onClick={() => setPolicy(true)}>Read the privacy policy</button>
                </p>
                {error && <p className="set-error" role="alert">{error}</p>}
                <div className="consent-actions">
                    <button type="button" className="set-button" disabled={busy} onClick={() => answer(false)}>No thanks</button>
                    <button type="button" className="set-button" disabled={busy} onClick={() => answer(true)}>Allow analytics</button>
                </div>
            </section>
            {policy && <LegalDialog which="privacy" onClose={closePolicy} />}
        </>
    );
}
