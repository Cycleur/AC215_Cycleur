'use client';
// The rider's analytics choice: loads it, asks for it once, saves changes, and is the only code that starts or stops analytics.
// It is mounted inside the signed-in app, so visitors are never tracked, and signing out or deleting the account unmounts it.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import DataService from '@/services/DataService';
import { analytics } from '@/lib/analytics';
import { allowedId, offKey, POLICY_VERSION, shouldAsk } from '@/lib/privacy.mjs';
import { useAuth } from './AuthProvider';
import ConsentBanner from './ConsentBanner';

const PrivacyContext = createContext(null);
export const usePrivacy = () => useContext(PrivacyContext);

const store = {
    get: key => { try { return !!localStorage.getItem(key); } catch { return false; } },
    set: (key, on) => { try { if (on) localStorage.setItem(key, '1'); else localStorage.removeItem(key); } catch { /* storage may be blocked */ } },
};

export default function PrivacyProvider({ children }) {
    const uid = useAuth().user?.uid;
    const [privacy, setPrivacy] = useState(null);       // null until loaded: nothing is sent and nothing is asked
    const [off, setOff] = useState(false);
    const latest = useRef(0);                           // an older answer never replaces a newer one

    // While mounted, analytics follow the stored choice; anything unknown means off. A layout effect, so analytics are on
    // before the pages inside (whose effects run first) report themselves.
    const id = allowedId(privacy, off);
    useLayoutEffect(() => { if (id) analytics.start(id); else analytics.stop(); }, [id]);
    useEffect(() => () => analytics.stop(), []);

    useEffect(() => {
        if (!uid) return;
        const abort = new AbortController();
        const load = async () => {
            const mine = ++latest.current;
            const unsaved = store.get(offKey(uid));
            setOff(unsaved);
            try {
                const result = unsaved ? await DataService.SetConsent('denied', POLICY_VERSION, uid) : await DataService.Privacy(abort.signal, uid);
                if (abort.signal.aborted || mine !== latest.current) return;
                if (unsaved) { store.set(offKey(uid), false); setOff(false); }
                setPrivacy(result);
            } catch { /* The last known choice stays; before the first answer that is "off". */ }
        };
        load();
        // A choice made on another device applies when the rider comes back to this one
        window.addEventListener('focus', load);
        // Turned off in another tab: stop here at once, then read the saved choice once that tab has saved it
        const elsewhere = event => {
            if (event.key !== offKey(uid)) return;
            if (!event.newValue) { load(); return; }
            latest.current += 1;                            // an answer on its way may still say yes
            analytics.stop();
            setOff(true);
        };
        window.addEventListener('storage', elsewhere);
        return () => { abort.abort(); window.removeEventListener('focus', load); window.removeEventListener('storage', elsewhere); };
    }, [uid]);

    const choose = useCallback(async allow => {
        const mine = ++latest.current;
        store.set(offKey(uid), !allow);
        if (!allow) { analytics.stop(); setOff(true); }  // at once, whatever happens to the request
        const result = await DataService.SetConsent(allow ? 'granted' : 'denied', POLICY_VERSION, uid);
        if (mine !== latest.current) return;
        store.set(offKey(uid), false);
        setOff(false);
        setPrivacy(result);
    }, [uid]);

    const value = useMemo(() => ({ privacy, off, analyticsOn: !!id, choose }), [privacy, off, id, choose]);
    return (
        <PrivacyContext.Provider value={value}>
            {children}
            {shouldAsk(privacy, off) && <ConsentBanner onChoose={choose} />}
        </PrivacyContext.Provider>
    );
}
