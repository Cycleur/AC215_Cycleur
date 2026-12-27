import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import React from 'react';
import * as signInWait from '../src/lib/sign-in-wait.mjs';

const require = createRequire(import.meta.url);
const { transformSync } = require('next/dist/build/swc');
function loadComponent(path, imports, globals = {}) {
    const source = readFileSync(new URL(path, import.meta.url), 'utf8');
    const { code } = transformSync(source, {
        jsc: { parser: { syntax: 'ecmascript', jsx: true }, transform: { react: { runtime: 'automatic' } } },
        module: { type: 'commonjs' },
    });
    const loaded = { exports: {} };
    new Function('require', 'module', 'exports', ...Object.keys(globals), code)(name => imports[name] ?? require(name), loaded, loaded.exports, ...Object.values(globals));
    return loaded.exports;
}

// Exercise provider handlers and Firebase events without a browser or real accounts.
function providerHarness(options = {}) {
    const slots = [], effects = [];
    let cursor = 0, before, token;
    const calls = { guest: 0, reset: 0, ready: 0, reload: 0 };
    function surface() {
        const listeners = new Map();
        return {
            addEventListener: (name, callback) => { if (!listeners.has(name)) listeners.set(name, new Set()); listeners.get(name).add(callback); },
            removeEventListener: (name, callback) => listeners.get(name)?.delete(callback),
            emit: name => Promise.all([...(listeners.get(name) || [])].map(callback => callback())),
        };
    }
    const window = surface(), document = { ...surface(), visibilityState: 'visible' };
    const hooks = {
        ...React,
        useCallback: callback => callback,
        useState(initial) {
            const index = cursor++;
            if (!(index in slots)) slots[index] = initial;
            return [slots[index], value => { slots[index] = typeof value === 'function' ? value(slots[index]) : value; }];
        },
        useRef(initial) {
            const index = cursor++;
            return slots[index] ??= { current: initial };
        },
        useEffect(effect, dependencies) {
            const index = cursor++, previous = slots[index];
            if (!previous || dependencies.some((value, i) => !Object.is(value, previous.dependencies[i]))) {
                const state = slots[index] = { dependencies };
                effects.push(() => { previous?.cleanup?.(); state.cleanup = effect(); });
            }
        },
    };
    const auth = { currentUser: null, authStateReady: async () => { calls.ready++; } };
    async function change(user) { await before(user); auth.currentUser = user; token(user); }
    const { default: Provider } = loadComponent('../src/components/AuthProvider.jsx', {
        react: hooks,
        'next/navigation': { usePathname: () => options.path || '/' },
        'firebase/auth': {
            beforeAuthStateChanged: (_, callback) => { before = callback; return () => {}; },
            onIdTokenChanged: (_, callback) => { token = callback; return () => {}; },
            getRedirectResult: async () => { if (options.redirectError) throw options.redirectError; return null; },
            signInAnonymously: async () => { calls.guest++; await change({ uid: 'guest', isAnonymous: true }); },
            signOut: async () => { options.events?.push('sign-out'); await change(null); },
            reload: async user => { calls.reload++; await options.reload?.(user); },
            deleteUser: async user => { options.events?.push('delete-auth:' + user.uid); if (options.deleteAuthError) throw options.deleteAuthError; await change(null); },
        },
        '@/lib/firebase': { firebaseAuth: () => auth, reauthenticateUser: async () => { options.events?.push('reauthenticate'); if (options.reauthError) throw options.reauthError; } },
        '@/services/DataService': { SyncUser: async () => ({}), DeleteAccountData: async uid => { options.events?.push('delete-data:' + uid); if (options.deleteError) throw options.deleteError; return { login_deleted: !!options.loginDeleted }; } },
        '@/lib/auth-session.mjs': { resetAuthSession: () => calls.reset++ },
        '@/lib/auth-errors.mjs': { messageFor: () => 'Sign-in failed' },
        './AuthModal': 'AuthModal',
        './Home': 'HomeScreen',
    }, { window, document });
    function render() {
        cursor = 0;
        const tree = Provider({ children: 'private application' });
        while (effects.length) effects.shift()();
        const [scope, modal] = tree.props.children;
        return { context: tree.props.value, scope, modal, hero: scope.props.children };
    }
    return { render, change, calls, focus: () => window.emit('focus'), visibility: state => { document.visibilityState = state; return document.emit('visibilitychange'); } };
}

test('the public hero is first; email/account modal opens only on an explicit action', async () => {
    const app = providerHarness();
    let view = app.render();
    assert.equal(view.scope.type, 'main');
    assert.equal(view.hero.type, 'HomeScreen');
    assert.equal(view.modal, false);
    assert.equal(app.calls.guest, 0);
    await app.change(null);
    view = app.render();
    assert.equal(view.modal, false);
    view.context.openAccount();
    view = app.render();
    assert.equal(view.modal.type, 'AuthModal');
    view.modal.props.onClose();
    assert.equal(app.render().modal, false);
    await app.change({ uid: 'email-user', emailVerified: false, isAnonymous: false });
    assert.equal(app.render().modal, false);
});

test('opening a ride waits for auth, enters guest mode and preserves the typed description', async () => {
    const app = providerHarness();
    app.render(); await app.change(null);
    const entering = app.render().hero.props.onStart('Along the water');
    assert.equal(app.render().context.busy, true);
    await entering;
    const view = app.render();
    assert.equal(app.calls.ready, 1);
    assert.equal(app.calls.guest, 1);
    assert.equal(view.context.user.isAnonymous, true);
    assert.deepEqual(view.context.entry, { view: 'map', text: 'Along the water' });
    assert.equal(view.scope.props.children, 'private application');
    assert.equal(view.modal, false);
    view.context.consumeEntry();
    assert.equal(app.render().context.entry, null);
});

test('guest linking keeps account state; switching and sign-out reset it without automatic modals', async () => {
    const app = providerHarness();
    app.render(); await app.change(null);
    await app.render().hero.props.onExplore();
    let view = app.render();
    view.context.consumeEntry();
    const guestKey = view.scope.key, resets = app.calls.reset;
    await app.change({ uid: 'guest', isAnonymous: false });
    view = app.render();
    assert.equal(view.scope.key, guestKey);
    assert.equal(app.calls.reset, resets);
    await app.change({ uid: 'other-user', isAnonymous: false });
    view = app.render();
    assert.notEqual(view.scope.key, guestKey);
    assert.equal(app.calls.reset, resets + 1);
    assert.equal(view.context.entry, null);
    view.context.openAccount();
    view = app.render();
    assert.notEqual(view.scope.key, view.modal.key);
    await view.context.logout();
    view = app.render();
    assert.equal(view.hero.type, 'HomeScreen');
    assert.equal(view.hero.props.value, '');
    assert.equal(view.modal, false);
    assert.equal(app.calls.guest, 1);
});


test('Google entry uses popup sign-in, links guests, and switches only when explicitly requested', async () => {
    const auth = { currentUser: null };
    const calls = [];
    const { googleSignIn } = loadComponent('../src/lib/firebase.js', {
        'firebase/app': { getApps: () => ['app'], getApp: () => 'app' },
        'firebase/auth': {
            getAuth: () => auth,
            GoogleAuthProvider: class { setCustomParameters(parameters) { assert.equal(parameters.prompt, 'select_account'); } },
            signInWithPopup: async () => { calls.push('sign-in'); },
            linkWithPopup: async user => { calls.push('link:' + user.uid); },
        },
    });
    await googleSignIn();
    auth.currentUser = { uid: 'guest', isAnonymous: true };
    await googleSignIn();
    await googleSignIn(true);
    assert.deepEqual(calls, ['sign-in', 'link:guest', 'sign-in']);
});

test('sign-in runs through the site itself over https, and phones go to Google and back instead of a popup', async () => {
    const auth = { currentUser: null };
    const calls = [];
    let config;
    const iphone = { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) AppleWebKit/605.1.15 CriOS/143.0 Mobile/15E148 Safari/604.1', maxTouchPoints: 5 };
    const desktop = { userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/143.0 Safari/537.36', maxTouchPoints: 0 };
    const load = (location, navigator) => loadComponent('../src/lib/firebase.js', {
        'firebase/app': { getApps: () => [], initializeApp: options => { config = options; return 'app'; } },
        'firebase/auth': {
            getAuth: () => auth,
            GoogleAuthProvider: class { setCustomParameters() {} },
            signInWithPopup: async () => { calls.push('popup'); },
            linkWithPopup: async user => { calls.push('link-popup:' + user.uid); },
            signInWithRedirect: async () => { calls.push('redirect'); },
            linkWithRedirect: async user => { calls.push('link-redirect:' + user.uid); },
        },
    }, { window: { location }, navigator });
    const site = { protocol: 'https:', host: 'cycleur.example.run.app' };
    const lib = load(site, iphone);
    assert.equal(lib.authDomainFor(site, 'project.firebaseapp.com'), 'cycleur.example.run.app');
    assert.equal(lib.authDomainFor({ protocol: 'http:', host: 'localhost:3000' }, 'project.firebaseapp.com'), 'project.firebaseapp.com');
    assert.equal(lib.signsInByRedirect(site, iphone), true);
    assert.equal(lib.signsInByRedirect(site, desktop), false);
    assert.equal(lib.signsInByRedirect({ protocol: 'http:', host: '192.168.1.5:3340' }, iphone), false);
    // An iPad asking for the desktop site still counts as a tablet
    assert.equal(lib.signsInByRedirect(site, { userAgent: desktop.userAgent.replace('Chrome/143.0 ', ''), maxTouchPoints: 5 }), true);

    // On the phone: pending saves are written first, then the page leaves for Google; a guest is linked
    await lib.googleSignIn(false, async () => { calls.push('flush'); });
    assert.equal(config.authDomain, 'cycleur.example.run.app');
    auth.currentUser = { uid: 'guest', isAnonymous: true };
    await lib.googleSignIn(false, async () => { calls.push('flush'); });
    await lib.googleSignIn(true);
    assert.deepEqual(calls, ['flush', 'redirect', 'flush', 'link-redirect:guest', 'redirect']);

    // On a computer the popup stays, and nothing is flushed (it would delay the popup past the click)
    calls.length = 0; auth.currentUser = null;
    await load(site, desktop).googleSignIn(false, async () => { calls.push('flush'); });
    assert.deepEqual(calls, ['popup']);
});

test('a Google sign-in that hangs keeps guest, map and email usable, then gives its button back', async () => {
    const slots = [];
    let cursor = 0;
    const hooks = { ...React, useState(initial) {
        const i = cursor++;
        if (!(i in slots)) slots[i] = initial;
        return [slots[i], value => { slots[i] = typeof value === 'function' ? value(slots[i]) : value; }];
    } };
    const { default: Entry } = loadComponent('../src/components/AuthCallout.jsx', {
        react: hooks,
        './AuthProvider': { useAuth: () => ({ user: null, ready: true, busy: false, refreshUser: async () => {}, openAccount() {} }) },
        './icons': { Icon: 'Icon' },
        '@/lib/firebase': { googleSignIn: () => new Promise(() => {}) },   // a popup tab that never comes back
        '@/lib/auth-errors.mjs': { messageFor: error => error.code },
        '@/lib/sign-in-wait.mjs': { waitForSignIn: attempt => signInWait.waitForSignIn(attempt, { doc: null, view: null, wait: 5 }) },
    });
    const render = () => { cursor = 0; return Entry({ onGuest() {}, onExplore() {} }); };
    const signingIn = render().props.children[0].props.children[0].props.onClick();
    const [row, email] = render().props.children;
    assert.equal(row.props.children[0].props.disabled, true);
    assert.deepEqual(row.props.children.slice(1).map(b => b.props.disabled), [false, false]);
    assert.equal(email.props.disabled, false);
    await signingIn;
    const after = render();
    assert.equal(after.props.children[0].props.children[0].props.disabled, false);
    assert.equal(after.props.children[3].props.children, signInWait.STUCK);
});

test('coming back from a failed Google sign-in by redirect opens the dialog with the reason, once', async () => {
    const failure = Object.assign(new Error('linked elsewhere'), { code: 'auth/credential-already-in-use' });
    const app = providerHarness({ redirectError: failure });
    app.render();
    await app.change({ uid: 'guest', isAnonymous: true });
    await new Promise(resolve => setTimeout(resolve, 0));
    let view = app.render();
    assert.equal(view.modal.type, 'AuthModal');
    assert.equal(view.modal.props.failure, 'Sign-in failed');
    view.modal.props.onClose();
    view = app.render();
    assert.equal(view.modal, false);
    view.context.openAccount();
    assert.equal(app.render().modal.props.failure, '');
});


test('sign-out waits for pending ride saves before cancelling the account scope', async () => {
    const app = providerHarness();
    app.render(); await app.change(null);
    await app.render().hero.props.onExplore();
    let finish;
    app.render().context.registerHistoryFlush(() => new Promise(resolve => { finish = resolve; }));
    const leaving = app.render().context.logout();
    assert.equal(app.render().context.user.uid, 'guest');
    finish(); await leaving;
    assert.equal(app.render().context.user, null);
});


test('account deletion reauthenticates, removes data, then deletes the Firebase login without flushing old saves', async () => {
    const events = [];
    const app = providerHarness({ events });
    app.render();
    await app.change({ uid: 'registered', isAnonymous: false, getIdToken: async () => events.push('refresh-token') });
    app.render().context.registerHistoryFlush(async () => { throw new Error('Deletion must discard pending history'); });
    await app.render().context.removeAccount('password');
    assert.deepEqual(events, ['reauthenticate', 'refresh-token', 'delete-data:registered', 'delete-auth:registered']);
    assert.equal(app.render().context.user, null);
});

test('a guest can delete everything without signing in again, even when Firebase calls the sign-in too old', async () => {
    for (const deleteAuthError of [undefined, Object.assign(new Error('old'), { code: 'auth/requires-recent-login' })]) {
        const events = [];
        const app = providerHarness({ events, deleteAuthError });
        app.render();
        await app.change({ uid: 'guest', isAnonymous: true, getIdToken: async () => {} });
        await app.render().context.removeAccount();
        assert.deepEqual(events, ['delete-data:guest', 'delete-auth:guest', ...(deleteAuthError ? ['sign-out'] : [])]);
        assert.equal(app.render().context.user, null);
    }
});

test('when the server has deleted the login, the browser only signs out', async () => {
    const events = [];
    const app = providerHarness({ events, loginDeleted: true });
    app.render();
    await app.change({ uid: 'registered', isAnonymous: false, getIdToken: async () => {} });
    await app.render().context.removeAccount('password');
    assert.deepEqual(events, ['reauthenticate', 'delete-data:registered', 'sign-out']);
    assert.equal(app.render().context.user, null);
});

test('the privacy policy opens without signing in, and no other page does', async () => {
    const scope = async path => { const app = providerHarness({ path }); app.render(); await app.change(null); return app.render().scope; };
    assert.equal((await scope('/privacy')).props.children, 'private application');
    for (const path of ['/', '/contact', '/assistant', '/privacy/x']) assert.equal((await scope(path)).props.children.type, 'HomeScreen');
});

test('failed data deletion preserves Firebase login and pauses the app for retry', async () => {
    const events = [];
    const app = providerHarness({ events, deleteError: new Error('Firestore unavailable') });
    app.render();
    await app.change({ uid: 'registered', isAnonymous: false, getIdToken: async () => {} });
    await assert.rejects(app.render().context.removeAccount('password'), /Firestore unavailable/);
    assert.equal(app.render().context.deleting, true);
    assert.equal(app.render().scope.type, 'main');
    assert.ok(!events.some(e => e.startsWith('delete-auth:')));
});

test('failed reauthentication cannot delete data or pause the app', async () => {
    const events = [];
    const app = providerHarness({ events, reauthError: new Error('Wrong password') });
    app.render();
    await app.change({ uid: 'registered', isAnonymous: false });
    await assert.rejects(app.render().context.removeAccount('bad-password'), /Wrong password/);
    assert.deepEqual(events, ['reauthenticate']);
    assert.equal(app.render().context.deleting, false);
});


test('sidebar deletion needs confirmation and targets only the chosen conversation', async () => {
    const slots = [];
    let cursor = 0;
    const { default: Sidebar } = loadComponent('../src/components/Sidebar.jsx', {
        react: { ...React, useState(initial) {
            const i = cursor++;
            if (!(i in slots)) slots[i] = initial;
            return [slots[i], value => { slots[i] = typeof value === 'function' ? value(slots[i]) : value; }];
        }, useRef: () => ({ current: null }), useCallback: callback => callback, useEffect() {}, useLayoutEffect() {} },
        'react-dom': { createPortal: node => node },
        './AuthProvider': { useAuth: () => ({ user: { uid: 'owner' }, openAccount() {} }) },
        './icons': { Icon: 'Icon' }, './Wordmark': 'Wordmark', './AccountMenu': 'AccountMenu',
        './Avatar': { default: 'Avatar', displayName: () => 'Owner' }, './LegalDialog': 'LegalDialog', './SettingsDialog': 'SettingsDialog',
        './mapStyle': { MAP_ATTRIBUTION: 'Map credits' },
    });
    const removed = [];
    const props = { rides: [{ id: 'ride-1', text: 'Quiet roads' }, { id: 'ride-2', text: 'Waterfront' }],
        onDeleteRide: async id => removed.push(id) };
    // Every element of the rendered sidebar, its menu and dialog components included (not rendered themselves)
    function render() {
        cursor = 0;
        const found = [];
        function visit(node) {
            if (!node || typeof node !== 'object') return;
            if (Array.isArray(node)) { node.forEach(visit); return; }
            found.push(node);
            visit(node.props?.children);
        }
        visit(Sidebar(props));
        return found;
    }
    const byName = name => render().find(node => typeof node.type === 'function' && node.type.name === name);
    // "⋯" on the first ride opens its menu; Delete there only asks
    const more = render().filter(node => node.type === 'button' && node.props.className === 'side-more');
    assert.equal(more.length, 2);
    more[0].props.onClick({ currentTarget: {} });
    byName('RideMenu').props.onDelete();
    assert.deepEqual(removed, []);
    assert.equal(byName('RideMenu'), undefined);
    const dialog = byName('ConfirmDelete');
    assert.equal(dialog.props.ride.id, 'ride-1');
    // Cancel deletes nothing; confirming deletes that ride alone
    dialog.props.onCancel();
    assert.equal(byName('ConfirmDelete'), undefined);
    assert.deepEqual(removed, []);
    render().filter(node => node.type === 'button' && node.props.className === 'side-more')[0].props.onClick({ currentTarget: {} });
    byName('RideMenu').props.onDelete();
    await byName('ConfirmDelete').props.onConfirm();
    assert.deepEqual(removed, ['ride-1']);
    assert.equal(byName('ConfirmDelete'), undefined);
});


test('returning to the tab refreshes verification claims without remounting the account', async () => {
    let tokens = 0;
    const app = providerHarness({ reload: async user => { user.emailVerified = true; } });
    app.render();
    await app.change({ uid: 'email-user', isAnonymous: false, emailVerified: false,
        getIdToken: async force => { assert.equal(force, true); tokens++; } });
    const before = app.render();
    await app.visibility('hidden');
    assert.equal(app.calls.reload, 0);
    await Promise.all([app.visibility('visible'), app.focus()]);
    const after = app.render();
    assert.equal(after.context.user.emailVerified, true);
    assert.equal(tokens, 1);
    assert.equal(app.calls.reload, 1);
    assert.equal(after.scope.key, before.scope.key);
    await app.focus();
    assert.equal(app.calls.reload, 1);
});

test('a verification check finishing after account switching cannot refresh the previous account', async () => {
    let finish, oldTokens = 0;
    const waiting = new Promise(resolve => { finish = resolve; });
    const app = providerHarness({ reload: async user => { await waiting; user.emailVerified = true; } });
    app.render();
    await app.change({ uid: 'old', emailVerified: false, getIdToken: async () => oldTokens++ });
    app.render();
    const checking = app.focus();
    await app.change({ uid: 'new', isAnonymous: true });
    app.render();
    finish(); await checking;
    assert.equal(app.render().context.user.uid, 'new');
    assert.equal(oldTokens, 0);
    await app.focus();
    assert.equal(app.calls.reload, 1);
});


test('compact homepage entry has three actions and hides for every authenticated account', async () => {
    const context = { user: null, ready: true, busy: false, refreshUser: async () => calls.push('refresh'),
        openAccount: () => calls.push('email') };
    const calls = [];
    const { default: Entry } = loadComponent('../src/components/AuthCallout.jsx', {
        react: { ...React, useState: initial => [initial, () => {}] },
        './AuthProvider': { useAuth: () => context }, './icons': { Icon: 'Icon' },
        '@/lib/firebase': { googleSignIn: async () => calls.push('google') },
        '@/lib/auth-errors.mjs': { messageFor: () => 'Failed' },
        '@/lib/sign-in-wait.mjs': signInWait,
    });
    const props = { onGuest: () => calls.push('guest'), onExplore: () => calls.push('map') };
    const entry = Entry(props);
    const [row, email] = entry.props.children;
    assert.equal(row.props.children.length, 3);
    await row.props.children[0].props.onClick();
    row.props.children[1].props.onClick();
    row.props.children[2].props.onClick();
    email.props.onClick();
    assert.deepEqual(calls, ['google', 'refresh', 'guest', 'map', 'email']);
    context.user = { uid: 'guest', isAnonymous: true };
    assert.equal(Entry(props), null);
    context.user = { uid: 'registered', isAnonymous: false };
    assert.equal(Entry(props), null);
});

test('Google or email sign-in keeps the typed homepage preference across the account remount', async () => {
    const app = providerHarness();
    app.render(); await app.change(null);
    app.render().hero.props.onChange('Along the water');
    await app.change({ uid: 'registered', emailVerified: true });
    assert.deepEqual(app.render().context.entry, { view: 'home', text: 'Along the water' });
    app.render().context.consumeEntry();
    assert.equal(app.render().context.entry, null);
});

test('open-map guest entry carries the typed preference into the map', async () => {
    const app = providerHarness();
    app.render(); await app.change(null);
    app.render().hero.props.onChange('Quiet roads');
    await app.render().hero.props.onExplore();
    assert.deepEqual(app.render().context.entry, { view: 'map', text: 'Quiet roads' });
});

test('the name in Settings is trimmed, saved to the account and shown at once; an empty one is refused', async () => {
    const calls = [], state = [];
    let cursor = 0, failing = false;
    const { default: NameEditor } = loadComponent('../src/components/NameEditor.jsx', {
        react: { ...React, useState: initial => { const i = cursor++; if (!(i in state)) state[i] = initial; return [state[i], value => { state[i] = value; }]; } },
        '@/lib/firebase': { saveName: async name => { if (failing) throw { code: 'auth/network-request-failed' }; calls.push(name); } },
        '@/lib/auth-errors.mjs': { messageFor: error => error.code },
        './AuthProvider': { useAuth: () => ({ refreshUser: async () => calls.push('refresh') }) },
        './Avatar': { displayName: () => 'Old Name' },
    });
    const render = () => { cursor = 0; return NameEditor({ user: {} }); };
    const submit = () => render().props.onSubmit({ preventDefault() {} });
    render().props.children[1].props.onClick();
    const input = () => render().props.children[0];
    assert.equal(input().props.value, 'Old Name');
    input().props.onChange({ target: { value: '   ' } });
    await submit();
    assert.deepEqual(calls, []);
    input().props.onChange({ target: { value: '  New Name ' } });
    failing = true; await submit();
    assert.equal(render().props.children[2].props.children, 'auth/network-request-failed');      // still editing, nothing lost
    failing = false; await submit();
    assert.deepEqual(calls, ['New Name', 'refresh']);
    assert.equal(render().type, 'div');
});
