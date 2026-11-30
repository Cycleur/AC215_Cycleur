'use client';
import { useEffect, useRef, useState } from 'react';
import { createUserWithEmailAndPassword, EmailAuthProvider, linkWithCredential,
    reload, sendEmailVerification, sendPasswordResetEmail, signInAnonymously,
    signInWithEmailAndPassword } from 'firebase/auth';
import { firebaseAuth, googleSignIn } from '@/lib/firebase';
import { messageFor } from '@/lib/auth-errors.mjs';
import { useAuth } from './AuthProvider';
import { Icon } from './icons';

export default function AuthModal({ onClose }) {
    const { user, logout, refreshUser } = useAuth();
    const [mode, setMode] = useState('login');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState('');
    const [failure, setFailure] = useState('');
    const [switchAccount, setSwitchAccount] = useState(false);
    const box = useRef(null);
    useEffect(() => {
        const previous = document.activeElement;
        box.current?.focus();
        const key = e => {
            if (e.key === 'Escape' && !busy) onClose?.();
            if (e.key !== 'Tab') return;
            const items = [...box.current.querySelectorAll('button:not(:disabled), input:not(:disabled)')];
            if (!items.length) { e.preventDefault(); return; }
            const first = items[0], last = items[items.length - 1];
            if (e.shiftKey && (document.activeElement === first || document.activeElement === box.current)) { e.preventDefault(); last?.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
        };
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('keydown', key); previous?.focus(); };
    }, [onClose, busy]);
    async function run(action) {
        setBusy(true); setFailure(''); setNotice('');
        try { await action(); } catch (error) { setFailure(messageFor(error, user?.isAnonymous)); }
        finally { setBusy(false); }
    }
    const guest = user?.isAnonymous;
    async function google() {
        await googleSignIn(switchAccount);
        refreshUser(); onClose?.();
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
            refreshUser();
            if (mode === 'register' || (guest && !switchAccount)) {
                await sendEmailVerification(result.user);
                setNotice('Account created. Check your inbox to verify your email.');
            } else onClose?.();
        });
    }
    return <div className="auth-backdrop">
        <section className="auth-modal" role="dialog" aria-modal="true" aria-labelledby="auth-title" tabIndex={-1} ref={box}>
            {onClose && <button className="auth-close side-icon" aria-label="Close account" disabled={busy} onClick={onClose}><Icon name="close" /></button>}
            <h2 id="auth-title">{user && !guest ? 'Your account' : mode === 'reset' ? 'Reset password' : guest && !switchAccount ? 'Upgrade your guest account' : mode === 'register' ? 'Create an account' : 'Welcome to Cycleur'}</h2>
            {user && !guest ? <>
                <p>{user.email || user.displayName}</p>
                <p>{user.emailVerified ? 'Email verified' : 'Email not verified'}</p>
                {!user.emailVerified && <>
                    <button disabled={busy} onClick={() => run(async () => { await sendEmailVerification(firebaseAuth().currentUser); setNotice('Verification email sent.'); })}>Send verification email</button>
                    <button disabled={busy} onClick={() => run(async () => { const current = firebaseAuth().currentUser; await reload(current); await current.getIdToken(true); refreshUser(); setNotice(current.emailVerified ? 'Email verified.' : 'Email is not verified yet. Check your inbox.'); })}>I verified my email</button>
                </>}
                <button disabled={busy} onClick={() => run(async () => { if (user.email) { await sendPasswordResetEmail(firebaseAuth(), user.email); setNotice('Password reset email sent.'); } })}>Reset password</button>
                <button disabled={busy} onClick={() => run(logout)}>Sign out</button>
            </> : <>
                {guest && <p>{switchAccount ? 'Signing in switches accounts. Guest rides will not transfer, and you may not be able to return to this guest.' : 'Keep this guest UID and its local rides by adding a sign-in method.'}</p>}
                {mode !== 'reset' && <button disabled={busy} onClick={() => run(google)}>Continue with Google</button>}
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
                </> : <button disabled={busy} onClick={() => run(async () => { await signInAnonymously(firebaseAuth()); onClose?.(); })}>Continue as guest</button>}
            </>}
            {notice && <p role="status">{notice}</p>}
            {failure && <p className="auth-error" role="alert">{failure}</p>}
        </section>
    </div>;
}
