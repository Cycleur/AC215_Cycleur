'use client';
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { beforeAuthStateChanged, deleteUser, getRedirectResult, onIdTokenChanged, reload, signInAnonymously, signOut } from 'firebase/auth';
import { firebaseAuth, reauthenticateUser } from '@/lib/firebase';
import DataService from '@/services/DataService';
import { resetAuthSession } from '@/lib/auth-session.mjs';
import { messageFor } from '@/lib/auth-errors.mjs';
import AuthModal from './AuthModal';
import HomeScreen from './Home';

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

export default function AuthProvider({ children }) {
    const [user, setUser] = useState(null);
    const [ready, setReady] = useState(false);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [modal, setModal] = useState(false);
    const [deleting, setDeleting] = useState(false);
    const [revision, setRevision] = useState(0);
    const [session, setSession] = useState(0);
    const [visitorText, setVisitorText] = useState('');
    const [entry, setEntry] = useState(null);
    const [returnFailure, setReturnFailure] = useState('');   // why a sign-in by redirect (phones) failed, for the dialog
    const uid = useRef(null);
    const guestJob = useRef(null);
    const historyFlush = useRef(null);
    const registerHistoryFlush = useCallback(callback => {
        historyFlush.current = callback;
        return () => { if (historyFlush.current === callback) historyFlush.current = null; };
    }, []);
    useEffect(() => {
        let stopBefore, stopToken;
        try {
            const auth = firebaseAuth();
            stopBefore = beforeAuthStateChanged(auth, async next => {
                if (uid.current !== (next?.uid ?? null)) {
                    if (uid.current) await historyFlush.current?.();
                    setDeleting(false); setError('');
                    resetAuthSession();
                    setUser(null);
                    setSession(s => s + 1);
                    if (uid.current) { setVisitorText(''); setEntry(null); }
                }
            });
            stopToken = onIdTokenChanged(auth, next => {
                uid.current = next?.uid ?? null;
                setUser(next);
                setReady(true);
                if (!next) setModal(false);
                setRevision(r => r + 1);
                if (next) DataService.SyncUser(next.uid).catch(error => {
                    if (uid.current === next.uid && error.name !== 'AbortError') {
                        setError(error.message);
                        if (error.status === 410) { setDeleting(true); setModal(true); }
                    }
                });
            });
            // Back from Google's page (phones sign in by redirect, lib/firebase.js): a successful sign-in has already
            // arrived above; a failed sign-in or guest upgrade is told in the account dialog, as a popup's failure is.
            getRedirectResult(auth).catch(error => { setReturnFailure(messageFor(error, auth.currentUser?.isAnonymous)); setModal(true); });
        } catch { setError('Could not initialize sign-in. Check the Firebase web configuration.'); setReady(true); }
        return () => { stopBefore?.(); stopToken?.(); resetAuthSession(); };
    }, []);
    useEffect(() => {
        if (!user || user.isAnonymous || user.emailVerified || deleting) return;
        let stopped = false, pending = false;
        async function checkVerification() {
            if (stopped || pending || document.visibilityState !== 'visible') return;
            const auth = firebaseAuth();
            if (auth.currentUser !== user) return;
            pending = true;
            try {
                await reload(user);
                if (stopped || auth.currentUser !== user || !user.emailVerified) return;
                await user.getIdToken(true); // Refresh verified claims for the API and profile sync.
                if (!stopped && auth.currentUser === user) {
                    setUser(user); setRevision(r => r + 1);
                }
            } catch { /* A return while offline should not interrupt the app; manual refresh remains available. */ }
            finally { pending = false; }
        }
        window.addEventListener('focus', checkVerification);
        document.addEventListener('visibilitychange', checkVerification);
        return () => {
            stopped = true;
            window.removeEventListener('focus', checkVerification);
            document.removeEventListener('visibilitychange', checkVerification);
        };
    }, [user, user?.isAnonymous, user?.emailVerified, deleting]);
    async function enterGuest(text = '') {
        if (guestJob.current) return guestJob.current;
        setEntry({ view: 'map', text }); setBusy(true); setError('');
        guestJob.current = (async () => {
            try {
                const auth = firebaseAuth();
                await auth.authStateReady();
                if (!auth.currentUser) await signInAnonymously(auth);
            } catch (error) { setEntry(null); setError(messageFor(error)); }
            finally { setBusy(false); guestJob.current = null; }
        })();
        return guestJob.current;
    }
    async function removeAccount(password) {
        const current = firebaseAuth().currentUser;
        if (!current || current.isAnonymous) return;
        await reauthenticateUser(password); // Firebase requires a recent login for permanent deletion.
        await current.getIdToken(true);
        historyFlush.current = null;
        setDeleting(true); // Unmount the app and discard pending saves before removing server data.
        resetAuthSession();
        await DataService.DeleteAccountData(current.uid);
        await deleteUser(current);
        try {
            for (let i = localStorage.length - 1; i >= 0; i--) {
                const key = localStorage.key(i);
                if (key?.startsWith('cycleur-') && key.endsWith(':' + current.uid)) localStorage.removeItem(key);
            }
        } catch { /* Device storage may be unavailable. */ }
        setModal(false); setDeleting(false); setError('');
    }
    // Only authenticated application state mounts; the public hero needs no API requests.
    return <AuthContext.Provider value={{ user, ready, busy, error, entry: entry || (visitorText ? { view: 'home', text: visitorText } : null), deleting, removeAccount, registerHistoryFlush, consumeEntry: () => { setEntry(null); setVisitorText(''); },
        // openAccount(): sign in (or the account); 'manage': the account's details; 'switch': sign in to another account
        openAccount: mode => setModal(typeof mode === 'string' ? mode : true),
        // Pending ride saves, written before the page leaves for Google's sign-in page (phones)
        flushHistory: () => historyFlush.current?.(),
        refreshUser: async () => {
            const current = firebaseAuth().currentUser;
            if (current) await current.getIdToken(true); // Linking must refresh the provider/verification claims.
            if (firebaseAuth().currentUser?.uid === current?.uid) { setUser(current); setRevision(r => r + 1); }
        },
        logout: () => signOut(firebaseAuth()), revision }}>
        {user && !deleting ? <AccountScope key={`account:${user.uid}:${session}`} blocked={!!modal}>{children}</AccountScope>
            : <main key={`visitor:${session}`} className="app" data-view="home" inert={modal || undefined}>
                <HomeScreen open value={visitorText} onChange={setVisitorText} onStart={enterGuest} onExplore={() => enterGuest(visitorText.trim())} />
            </main>}
        {modal && <AuthModal key={`modal:${user?.uid || 'signed-out'}:${session}`} start={typeof modal === 'string' ? modal : undefined} failure={returnFailure}
            onClose={() => { setModal(false); setReturnFailure(''); }} />}
    </AuthContext.Provider>;
}
function AccountScope({ children, blocked }) { return <div inert={blocked || undefined}>{children}</div>; }
