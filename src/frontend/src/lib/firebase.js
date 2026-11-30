import { getApp, getApps, initializeApp } from 'firebase/app';
import { EmailAuthProvider, getAuth, GoogleAuthProvider, linkWithPopup, reauthenticateWithCredential, reauthenticateWithPopup, signInWithPopup } from 'firebase/auth';

// Public web configuration; Admin credentials stay in the API service.
export function firebaseAuth() {
    const app = getApps().length ? getApp() : initializeApp({
        apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
        authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
        projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
        storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET,
        messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
        appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID,
    });
    return getAuth(app);
}

// A guest upgrades by linking; switching to an existing account is always explicit.
export async function googleSignIn(switchAccount = false) {
    const auth = firebaseAuth();
    const provider = new GoogleAuthProvider();
    provider.setCustomParameters({ prompt: 'select_account' });
    return auth.currentUser?.isAnonymous && !switchAccount
        ? linkWithPopup(auth.currentUser, provider) : signInWithPopup(auth, provider);
}


export async function reauthenticateUser(password) {
    const user = firebaseAuth().currentUser;
    if (user.providerData.some(p => p.providerId === 'google.com')) {
        return reauthenticateWithPopup(user, new GoogleAuthProvider());
    }
    return reauthenticateWithCredential(user, EmailAuthProvider.credential(user.email, password));
}
