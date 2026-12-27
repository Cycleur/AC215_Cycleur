'use client';
import { useEffect, useRef, useState } from 'react';
import { createUserWithEmailAndPassword, EmailAuthProvider, linkWithCredential,
    reload, sendEmailVerification, sendPasswordResetEmail, signInAnonymously,
    signInWithEmailAndPassword } from 'firebase/auth';
import { firebaseAuth, googleSignIn } from '@/lib/firebase';
import { sendVerification, verificationRetryAt } from '@/lib/verification-email.mjs';
import { messageFor } from '@/lib/auth-errors.mjs';
import { waitForSignIn } from '@/lib/sign-in-wait.mjs';
import { useAuth } from './AuthProvider';
import Avatar, { displayName } from './Avatar';
import { Icon } from './icons';

// start='switch' opens on adding another account (Add account in the account card), start='delete' on deleting this one
// (Settings > Privacy & Data), the only account action a guest has besides signing in.
// failure is the error from a redirect sign-in, which phones use; it is shown when the dialog opens.
export default function AuthModal({ onClose, start, failure: returned = '' }) {
    const { user, logout, refreshUser, removeAccount, deleting, flushHistory } = useAuth();
    const [mode, setMode] = useState('login');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState('');
    const [failure, setFailure] = useState(returned);
    // A pending Google sign-in disables only its own button; guest, email and close stay usable
    const [connecting, setConnecting] = useState(false);
    const [switchAccount, setSwitchAccount] = useState(false);
    const [adding, setAdding] = useState(start === 'switch');
    const [confirmDelete, setConfirmDelete] = useState(start === 'delete');
    const [retryAt, setRetryAt] = useState(verificationRetryAt(user));
    const [now, setNow] = useState(Date.now());
    const verificationWait = Math.max(0, Math.ceil((retryAt - now) / 1000));
    useEffect(() => {
        if (retryAt <= Date.now()) return;
        const timer = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(timer);
    }, [retryAt]);
    async function verifyEmail(current) {
        const result = await sendVerification(current, sendEmailVerification);
        setNotice(result.notice); setRetryAt(result.retryAt); setNow(Date.now());
    }
    const box = useRef(null);
    useEffect(() => {
        const previous = document.activeElement;
        box.current?.focus();
        const key = e => {
            if (e.key === 'Escape' && !busy && !deleting) onClose?.();
            if (e.key !== 'Tab') return;
            const items = [...box.current.querySelectorAll('button:not(:disabled), input:not(:disabled), a[href]')];
            if (!items.length) { e.preventDefault(); return; }
            const first = items[0], last = items[items.length - 1];
            if (e.shiftKey && (document.activeElement === first || document.activeElement === box.current)) { e.preventDefault(); last?.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
        };
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('keydown', key); previous?.focus(); };
    }, [onClose, busy, deleting]);
    async function run(action) {
        setBusy(true); setFailure(''); setNotice('');
        try { await action(); } catch (error) { setFailure(messageFor(error, user?.isAnonymous)); }
        finally { setBusy(false); }
    }
    const guest = user?.isAnonymous;
    const guestDelete = guest && (start === 'delete' || deleting);
    const manage = user && !adding && (!guest || guestDelete);
    async function google() {
        setConnecting(true); setFailure(''); setNotice('');
        // If the sign-in finishes after waitForSignIn gives up, it still signs in and closes the dialog
        const attempt = googleSignIn(switchAccount || adding, flushHistory).then(async () => { await refreshUser(); onClose?.(); });
        try { await waitForSignIn(attempt); } catch (error) { setFailure(messageFor(error, guest)); }
        finally { setConnecting(false); }
    }
    async function submit(e) {
        e.preventDefault();
        await run(async () => {
            const auth = firebaseAuth();
            if (mode === 'reset') {
                await sendPasswordResetEmail(auth, email);
                setNotice('If this email has an account, a password reset link has been sent.'); return;
            }
            let result;
            if (guest && !switchAccount) result = await linkWithCredential(auth.currentUser, EmailAuthProvider.credential(email, password));
            else if (mode === 'register') result = await createUserWithEmailAndPassword(auth, email, password);
            else result = await signInWithEmailAndPassword(auth, email, password);
            await refreshUser();
            if (mode === 'register' || (guest && !switchAccount)) {
                await verifyEmail(result.user);
            } else onClose?.();
        });
    }
    return <div className="auth-backdrop">
        <section className="auth-modal" role="dialog" aria-modal="true" aria-labelledby="auth-title" tabIndex={-1} ref={box}>
            {onClose && <button className="auth-close side-icon" aria-label="Close account" disabled={busy || deleting} onClick={onClose}><Icon name="close" /></button>}
            <h2 id="auth-title">{manage ? guestDelete ? 'Delete guest account' : 'Manage account' : adding && mode !== 'reset' ? 'Add another account' : mode === 'reset' ? 'Reset password' : guest && !switchAccount ? 'Upgrade your guest account' : mode === 'register' ? 'Create an account' : 'Welcome to Cycleur'}</h2>
            {manage ? <>
                <div className="auth-who">
                    <Avatar user={user} size={56} />
                    <b>{displayName(user)}</b>
                    <span>{guest ? 'Guest account in this browser' : user.email}</span>
                    {!guest && <small className={user.emailVerified ? 'ok' : 'warn'}>{user.emailVerified ? 'Email verified' : 'Email not verified'}</small>}
                </div>
                {!guest && !user.emailVerified && <>
                    <button disabled={busy || verificationWait > 0} onClick={() => run(() => verifyEmail(firebaseAuth().currentUser))}>{verificationWait > 0 ? `Resend email in ${verificationWait}s` : 'Send verification email'}</button>
                    <button disabled={busy} onClick={() => run(async () => { const current = firebaseAuth().currentUser; await reload(current); await current.getIdToken(true); await refreshUser(); setNotice(current.emailVerified ? 'Email verified.' : 'Email is not verified yet. Check your inbox.'); })}>I verified my email</button>
                </>}
                {!guest && <button disabled={busy} onClick={() => run(async () => { if (user.email) { await sendPasswordResetEmail(firebaseAuth(), user.email); setNotice('Password reset email sent.'); } })}>Reset password</button>}
                {(!guest || deleting) && <button disabled={busy} onClick={() => run(logout)}>Sign out</button>}
                {confirmDelete || deleting ? <form onSubmit={e => { e.preventDefault(); run(() => removeAccount(password)); }}>
                    <p>Delete your account, all saved rides and conversations permanently? This cannot be undone. You can download a copy first in Settings › Privacy &amp; Data.</p>
                    {deleting && <p>Deletion is incomplete. The app is paused to protect your data. Retry below or sign out.</p>}
                    {user.providerData?.some(p => p.providerId === 'password') && !user.providerData?.some(p => p.providerId === 'google.com') &&
                        <label>Confirm password<input type="password" autoComplete="current-password" required value={password} onChange={e => setPassword(e.target.value)} disabled={busy} /></label>}
                    <button className="settings-danger" disabled={busy}>Permanently delete account</button>
                    {!deleting && <button type="button" disabled={busy} onClick={() => { if (guest) { onClose?.(); return; } setConfirmDelete(false); setPassword(''); }}>Cancel</button>}
                </form> : <button className="settings-danger" disabled={busy} onClick={() => { setConfirmDelete(true); setPassword(''); setFailure(''); setNotice(''); }}>Delete account</button>}
            </> : <>
                {adding && <p>You will switch to the account you sign in with. Your current account and its rides stay as they are.</p>}
                {guest && <p>{switchAccount ? 'Signing in switches accounts. Guest rides will not transfer, and you may not be able to return to this guest.' : 'Keep your guest rides and conversations by adding a sign-in method.'}</p>}
                {mode !== 'reset' && <button disabled={busy || connecting} onClick={google}>{connecting ? 'Connecting to Google...' : 'Continue with Google'}</button>}
                <form onSubmit={submit}>
                    <label>Email<input type="email" autoComplete="email" required value={email} onChange={e => setEmail(e.target.value)} disabled={busy} /></label>
                    {mode !== 'reset' && <label>Password<input type="password" minLength={mode === 'register' || guest && !switchAccount ? 6 : undefined} autoComplete={mode === 'register' || guest && !switchAccount ? 'new-password' : 'current-password'} required value={password} onChange={e => setPassword(e.target.value)} disabled={busy} /></label>}
                    <button className="auth-primary" disabled={busy}>{busy ? 'Please wait...' : mode === 'reset' ? 'Send reset link' : guest && !switchAccount ? 'Create account and keep rides' : mode === 'register' ? 'Register' : 'Sign in'}</button>
                </form>
                {(!guest || switchAccount) && <button className="text-button" disabled={busy} onClick={() => { setMode(mode === 'register' ? 'login' : 'register'); setFailure(''); setPassword(''); }}>{mode === 'register' ? 'Already have an account? Sign in' : 'Create an account'}</button>}
                <button className="text-button" disabled={busy} onClick={() => setMode(mode === 'reset' ? 'login' : 'reset')}>{mode === 'reset' ? 'Back to sign in' : 'Forgot password?'}</button>
                {guest ? <>
                    <button disabled={busy} onClick={() => { setSwitchAccount(s => !s); setMode('login'); setPassword(''); setFailure(''); }}>{switchAccount ? 'Keep and upgrade this guest instead' : 'Sign in to an existing account instead'}</button>
                    <button disabled={busy} onClick={() => run(logout)}>Sign out of guest</button>
                </> : adding ? <button disabled={busy} onClick={() => { setAdding(false); setMode('login'); setFailure(''); setNotice(''); }}>Back to your account</button>
                    : <button disabled={busy} onClick={() => run(async () => { await signInAnonymously(firebaseAuth()); onClose?.(); })}>Continue as guest</button>}
                <p className="auth-policy">How we use your data: <a href="/privacy" target="_blank" rel="noreferrer">Privacy Policy</a></p>
            </>}
            {notice && <p role="status">{notice}</p>}
            {failure && <p className="auth-error" role="alert">{failure}</p>}
        </section>
    </div>;
}
