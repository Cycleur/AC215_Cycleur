'use client';
// Under an answer that noticed a riding habit: nothing is kept unless the rider taps Remember
import { useState } from 'react';

export default function MemoryCard({ items, saved, onRemember }) {
    const [state, setState] = useState('ask');       // ask | saving | dismissed
    const [error, setError] = useState('');
    if (state === 'dismissed' && !saved) return null;

    async function keep() {
        setState('saving'); setError('');
        try { await onRemember(); }
        catch (failure) { setError(failure.message || 'Could not save that. Please try again.'); }
        finally { setState('ask'); }
    }

    return (
        <div className="memory-card" role="group" aria-label="Remember for later rides">
            <b>{saved ? 'Remembered' : 'Remember for later rides?'}</b>
            <ul>{items.map(item => <li key={`${item.kind}:${item.text}`}>{item.text}</li>)}</ul>
            {saved ? <small>You can delete it in Settings.</small> : (
                <div className="memory-actions">
                    <button type="button" className="text-button" disabled={state === 'saving'} onClick={keep}>
                        {state === 'saving' ? 'Saving…' : 'Remember'}
                    </button>
                    <button type="button" className="text-button" disabled={state === 'saving'} onClick={() => setState('dismissed')}>Not now</button>
                </div>
            )}
            {error && <small role="alert" className="memory-error">{error}</small>}
        </div>
    );
}
