'use client';
// Settings › Account: change the name on the account. Firebase keeps it; the API copies it from the refreshed sign-in token.
import { useState } from 'react';
import { saveName } from '@/lib/firebase';
import { messageFor } from '@/lib/auth-errors.mjs';
import { useAuth } from './AuthProvider';
import { displayName } from './Avatar';

const MAX = 60;

export default function NameEditor({ user }) {
    const { refreshUser } = useAuth();
    const [text, setText] = useState(null);            // null: not editing
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const name = text?.trim();
    async function save(e) {
        e.preventDefault();
        if (!name || busy) return;
        setBusy(true); setError('');
        try { await saveName(name); await refreshUser(); setText(null); }
        catch (failure) { setError(messageFor(failure)); }
        finally { setBusy(false); }
    }
    if (text === null) {
        return (
            <div className="set-photo">
                <span>The name on your account.</span>
                <button type="button" className="set-button" onClick={() => setText(displayName(user))}>Change name</button>
            </div>
        );
    }
    return (
        <form className="set-photo set-name" onSubmit={save}>
            <input type="text" aria-label="Your name" autoComplete="name" maxLength={MAX} value={text} autoFocus disabled={busy} onChange={e => setText(e.target.value)} />
            <div className="set-control">
                <button type="button" className="set-button" disabled={busy} onClick={() => { setText(null); setError(''); }}>Cancel</button>
                <button type="submit" className="set-button" disabled={busy || !name}>{busy ? 'Saving…' : 'Save'}</button>
            </div>
            {error && <p className="set-error" role="alert">{error}</p>}
        </form>
    );
}
