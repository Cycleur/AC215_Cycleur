// Opt-in integration check against the configured Firebase project and local Compose proxy.
// Creates disposable test users and deletes them in finally; sends no emails.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { sessionFetch } from '../src/lib/auth-session.mjs';
import { initializeApp, deleteApp } from 'firebase/app';
import { getAuth, inMemoryPersistence, setPersistence, signInAnonymously, signOut,
    EmailAuthProvider, linkWithCredential, signInWithEmailAndPassword,
    createUserWithEmailAndPassword, deleteUser } from 'firebase/auth';

const app = initializeApp({
    apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
    authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
    projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
});
const auth = getAuth(app);
const users = new Map();
const origin = process.env.AUTH_TEST_ORIGIN || 'http://localhost:3000';
const email = `cycleur-auth-test-${randomUUID()}@example.invalid`;
const password = `Cycleur-${randomUUID()}!`;
async function identity(user) {
    const response = await fetch(`${origin}/api/auth/me`, {headers:{Authorization:`Bearer ${await user.getIdToken()}`}});
    assert.equal(response.status, 200, `proxy verification failed (${response.status}): ${await response.clone().text()}`);
    return response.json();
}
try {
    await setPersistence(auth, inMemoryPersistence);
    assert.equal((await fetch(`${origin}/api/auth/me`)).status, 401);
    assert.equal((await fetch(`${origin}/api/auth/me`, {headers:{Authorization:'Bearer invalid-token'}})).status, 401);
    let user = (await signInAnonymously(auth)).user;
    users.set(user.uid, user);
    const guestUid = user.uid;
    const areasResponse = await sessionFetch(user, origin + '/api/regions');
    assert.equal(areasResponse.status, 200, await areasResponse.clone().text());
    const { regions } = await areasResponse.json();
    assert.ok(regions.length && regions.every(area => area.bbox?.length === 4));
    const cellsResponse = await sessionFetch(user, origin + '/api/regions/city_ma_boston_big');
    assert.equal(cellsResponse.status, 200, await cellsResponse.clone().text());
    assert.ok((await cellsResponse.json()).h3_index.length);
    const planResponse = await sessionFetch(user, origin + '/api/route/plan', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ region_id: 'city_ma_boston_big',
            origin: { lat: 42.36, lon: -71.06 }, destination: { lat: 42.37, lon: -71.07 } }),
    });
    assert.equal(planResponse.status, 200, await planResponse.clone().text());
    assert.ok((await planResponse.json()).shortest.geometry.coordinates.length > 1);
    console.log('PASS: authenticated region list, region cells and shortest-route POST return 200');
    assert.equal((await identity(user)).uid, guestUid);
    assert.equal((await identity(user)).is_anonymous, true);
    await linkWithCredential(user, EmailAuthProvider.credential(email, password));
    assert.equal(auth.currentUser.uid, guestUid);
    assert.equal(auth.currentUser.isAnonymous, false);
    assert.equal((await identity(user)).uid, guestUid);
    console.log('PASS: guest token verified through proxy; email upgrade preserves UID');
    await signOut(auth);
    assert.equal(auth.currentUser, null);
    await assert.rejects(signInWithEmailAndPassword(auth, email, 'Wrong-password!'));
    user = (await signInWithEmailAndPassword(auth, email, password)).user;
    users.set(user.uid, user);
    assert.equal(user.uid, guestUid);
    assert.equal((await identity(user)).is_anonymous, false);
    console.log('PASS: sign-out, password login, invalid credentials');
    await signOut(auth);
    const guest = (await signInAnonymously(auth)).user;
    users.set(guest.uid, guest);
    await assert.rejects(linkWithCredential(guest, EmailAuthProvider.credential(email, password)),
        error => ['auth/email-already-in-use', 'auth/credential-already-in-use'].includes(error.code));
    assert.equal(auth.currentUser.uid, guest.uid);
    assert.equal(auth.currentUser.isAnonymous, true);
    await signInWithEmailAndPassword(auth, email, password);
    assert.equal(auth.currentUser.uid, guestUid);
    console.log('PASS: conflict keeps guest identity; explicit login switches account');
    await signOut(auth);
    const registered = (await createUserWithEmailAndPassword(auth, `cycleur-register-${randomUUID()}@example.invalid`, password)).user;
    users.set(registered.uid, registered);
    assert.equal((await identity(registered)).email_verified, false);
    console.log('PASS: standalone registration and unverified-email claim');
} finally {
    const cleanup = await Promise.allSettled([...users.values()].map(user => deleteUser(user)));
    for (const result of cleanup) if (result.status === 'rejected') console.error('Test-user cleanup failed:', result.reason.code);
    await deleteApp(app);
    assert.ok(cleanup.every(result => result.status === 'fulfilled'), 'Disposable test-user cleanup failed');
}
