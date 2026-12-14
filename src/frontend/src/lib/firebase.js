import { getApp, getApps, initializeApp } from 'firebase/app';
import { EmailAuthProvider, getAuth, GoogleAuthProvider, linkWithPopup, linkWithRedirect, reauthenticateWithCredential, reauthenticateWithPopup, signInWithPopup, signInWithRedirect } from 'firebase/auth';

// Sign-in runs through this site's own /__/auth (next.config.js forwards it to the project's firebaseapp.com), so Google's
// sign-in and the app share one site and a browser that blocks third-party storage (Safari, every browser on an iPhone)
// cannot cut the way back. Plain-http hosts (local development) keep the firebaseapp.com helper from the build.
export function authDomainFor(location, fallback) {
    return location?.protocol === 'https:' && location.host ? location.host : fallback;
}

// Phones and tablets sign in by going to Google's page and coming back, not in a popup: an iPhone opens the popup as a new
// tab (Chrome) or in Safari outside an app added to the home screen, and the page that opened it can lose track of it.
// Only where sign-in runs through this site (above): the way back must not depend on another site's storage.
export function signsInByRedirect(location, navigator) {
    const ua = navigator?.userAgent || '';
    const handheld = /iPhone|iPad|iPod|Android/i.test(ua) || (/Macintosh/.test(ua) && navigator?.maxTouchPoints > 1);
    return handheld && authDomainFor(location, null) !== null;
}

const browserLocation = () => (typeof window === 'undefined' ? null : window.location);

// Public web configuration; Admin credentials stay in the API service.
export function firebaseAuth() {
    const app = getApps().length ? getApp() : initializeApp({
        apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
        authDomain: authDomainFor(browserLocation(), process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN),
        projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
        storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET,
        messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
        appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID,
    });
    return getAuth(app);
}

// A guest upgrades by linking; switching to an existing account is always explicit.
// beforeLeave runs only when the page is about to go to Google's page (phones), so pending saves are not lost.
export async function googleSignIn(switchAccount = false, beforeLeave) {
    const auth = firebaseAuth();
    const provider = new GoogleAuthProvider();
    provider.setCustomParameters({ prompt: 'select_account' });
    const link = auth.currentUser?.isAnonymous && !switchAccount;
    if (signsInByRedirect(browserLocation(), typeof navigator === 'undefined' ? null : navigator)) {
        await beforeLeave?.();
        return link ? linkWithRedirect(auth.currentUser, provider) : signInWithRedirect(auth, provider);
    }
    return link ? linkWithPopup(auth.currentUser, provider) : signInWithPopup(auth, provider);
}


export async function reauthenticateUser(password) {
    const user = firebaseAuth().currentUser;
    if (user.providerData.some(p => p.providerId === 'google.com')) {
        return reauthenticateWithPopup(user, new GoogleAuthProvider());
    }
    return reauthenticateWithCredential(user, EmailAuthProvider.credential(user.email, password));
}
