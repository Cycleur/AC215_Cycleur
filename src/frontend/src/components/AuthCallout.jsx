'use client';
import { useState } from 'react';
import { Icon } from './icons';
import { useAuth } from './AuthProvider';
import { googleSignIn } from '@/lib/firebase';
import { messageFor } from '@/lib/auth-errors.mjs';
import { waitForSignIn } from '@/lib/sign-in-wait.mjs';

export default function AuthCallout({ onGuest, onExplore }) {
    const { user, ready, busy, error, openAccount, refreshUser } = useAuth();
    const [signingIn, setSigningIn] = useState(false);
    const [failure, setFailure] = useState('');
    if (user || !ready) return null;
    async function google() {
        setSigningIn(true); setFailure('');
        // Given up after a while (a sign-in tab that never comes back), the button returns and can be tried again
        try { await waitForSignIn(googleSignIn().then(() => refreshUser())); }
        catch (error) { setFailure(messageFor(error, user?.isAnonymous)); }
        finally { setSigningIn(false); }
    }
    // A Google sign-in under way holds only its own button: guest, the map and email stay open while it waits
    const disabled = !ready || busy;
    return <div className="home-auth" aria-label="Sign in or explore Cycleur" aria-busy={busy || signingIn}>
        <div className="home-auth-actions">
            <button type="button" className="home-auth-google" disabled={disabled || signingIn} onClick={google}>
                <span className="home-auth-google-icon"><img src="/google-g.png" width="18" height="18" alt="" /></span>
                <span>Continue with Google</span>
            </button>
            <button type="button" disabled={disabled} onClick={onGuest}><Icon name="account" /><span>Continue as guest</span></button>
            <button type="button" disabled={disabled} onClick={onExplore}><Icon name="map" /><span>Open the map first</span></button>
        </div>
        <button type="button" className="home-auth-email" disabled={disabled} onClick={openAccount}>Create account / Sign in with email</button>
        {(busy || signingIn) && <p role="status">{signingIn ? 'Connecting to Google...' : 'Opening the map...'}</p>}
        {(failure || error) && <p className="auth-error" role="alert">{failure || error}</p>}
    </div>;
}
