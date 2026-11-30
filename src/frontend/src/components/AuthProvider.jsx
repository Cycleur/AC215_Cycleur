'use client';
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { beforeAuthStateChanged, onIdTokenChanged, signInAnonymously, signOut } from 'firebase/auth';
import { firebaseAuth } from '@/lib/firebase';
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
    const [revision, setRevision] = useState(0);
    const [session, setSession] = useState(0);
    const [visitorText, setVisitorText] = useState('');
    const [entry, setEntry] = useState(null);
    const uid = useRef(null);
    const guestJob = useRef(null);
    useEffect(() => {
        let stopBefore, stopToken;
        try {
            const auth = firebaseAuth();
            stopBefore = beforeAuthStateChanged(auth, next => {
                if (uid.current !== (next?.uid ?? null)) {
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
            });
        } catch { setError('Could not initialize sign-in. Check the Firebase web configuration.'); setReady(true); }
        return () => { stopBefore?.(); stopToken?.(); resetAuthSession(); };
    }, []);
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
    // Only authenticated application state mounts; the public hero needs no API requests.
    return <AuthContext.Provider value={{ user, ready, busy, error, entry, consumeEntry: () => setEntry(null),
        openAccount: () => setModal(true),
        refreshUser: () => { setUser(firebaseAuth().currentUser); setRevision(r => r + 1); },
        logout: () => signOut(firebaseAuth()), revision }}>
        {user ? <AccountScope key={`account:${user.uid}:${session}`} blocked={modal}>{children}</AccountScope>
            : <main key={`visitor:${session}`} className="app" data-view="home" inert={modal || undefined}>
                <HomeScreen open value={visitorText} onChange={setVisitorText} onStart={enterGuest} onExplore={() => enterGuest()} />
            </main>}
        {modal && <AuthModal key={`modal:${user?.uid || 'signed-out'}:${session}`} onClose={() => setModal(false)} />}
    </AuthContext.Provider>;
}
function AccountScope({ children, blocked }) { return <div inert={blocked || undefined}>{children}</div>; }
