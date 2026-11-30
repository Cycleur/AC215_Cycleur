'use client';
import { useState } from 'react';
import { useAuth } from './AuthProvider';
import { googleSignIn } from '@/lib/firebase';
import { messageFor } from '@/lib/auth-errors.mjs';

export default function AuthCallout({ onGuest }) {
    const { user, ready, busy, error, openAccount, refreshUser } = useAuth();
    const [signingIn, setSigningIn] = useState(false);
    const [failure, setFailure] = useState('');
    if (user && !user.isAnonymous) return null;
    async function google() {
        setSigningIn(true); setFailure('');
        try { await googleSignIn(); await refreshUser(); }
        catch (error) { setFailure(messageFor(error, user?.isAnonymous)); }
        finally { setSigningIn(false); }
    }
    const disabled = !ready || busy || signingIn;
    return <aside className="home-auth" aria-label="Save your rides" aria-busy={busy || signingIn}>
        <h2>Save your rides</h2>
        <p>Sign in to sync routes and conversations with Ride Assistant across devices.</p>
        <div className="home-auth-actions">
            <button type="button" className="home-auth-google" disabled={disabled} onClick={google}>Continue with Google</button>
            <button type="button" disabled={disabled} onClick={onGuest}>{busy ? 'Opening your ride...' : 'Continue as guest'}</button>
        </div>
        <button type="button" className="home-auth-email" disabled={disabled} onClick={openAccount}>Create account / Sign in with email</button>
        <small>Sync is coming soon. Ride history stays on this browser for now.</small>
        {(!ready || busy || signingIn) && <p role="status">{!ready ? 'Loading your account...' : signingIn ? 'Connecting to Google...' : 'Opening the map...'}</p>}
        {(failure || error) && <p className="auth-error" role="alert">{failure || error}</p>}
    </aside>;
}
