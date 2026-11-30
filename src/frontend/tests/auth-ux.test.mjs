import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import React from 'react';

const require = createRequire(import.meta.url);
const { transformSync } = require('next/dist/build/swc');
function loadComponent(path, imports) {
    const source = readFileSync(new URL(path, import.meta.url), 'utf8');
    const { code } = transformSync(source, {
        jsc: { parser: { syntax: 'ecmascript', jsx: true }, transform: { react: { runtime: 'automatic' } } },
        module: { type: 'commonjs' },
    });
    const module = { exports: {} };
    new Function('require', 'module', 'exports', code)(name => imports[name] ?? require(name), module, module.exports);
    return module.exports;
}

// Exercise provider handlers and Firebase events without a browser or real accounts.
function providerHarness() {
    const slots = [], effects = [];
    let cursor = 0, before, token;
    const calls = { guest: 0, reset: 0, ready: 0 };
    const hooks = {
        ...React,
        useState(initial) {
            const index = cursor++;
            if (!(index in slots)) slots[index] = initial;
            return [slots[index], value => { slots[index] = typeof value === 'function' ? value(slots[index]) : value; }];
        },
        useRef(initial) {
            const index = cursor++;
            return slots[index] ??= { current: initial };
        },
        useEffect(effect) {
            const index = cursor++;
            if (!(index in slots)) { slots[index] = true; effects.push(effect); }
        },
    };
    const auth = { currentUser: null, authStateReady: async () => { calls.ready++; } };
    function change(user) { before(user); auth.currentUser = user; token(user); }
    const { default: Provider } = loadComponent('../src/components/AuthProvider.jsx', {
        react: hooks,
        'firebase/auth': {
            beforeAuthStateChanged: (_, callback) => { before = callback; return () => {}; },
            onIdTokenChanged: (_, callback) => { token = callback; return () => {}; },
            signInAnonymously: async () => { calls.guest++; change({ uid: 'guest', isAnonymous: true }); },
            signOut: async () => change(null),
        },
        '@/lib/firebase': { firebaseAuth: () => auth },
        '@/lib/auth-session.mjs': { resetAuthSession: () => calls.reset++ },
        '@/lib/auth-errors.mjs': { messageFor: () => 'Sign-in failed' },
        './AuthModal': 'AuthModal',
        './Home': 'HomeScreen',
    });
    function render() {
        cursor = 0;
        const tree = Provider({ children: 'private application' });
        while (effects.length) effects.shift()();
        const [scope, modal] = tree.props.children;
        return { context: tree.props.value, scope, modal, hero: scope.props.children };
    }
    return { render, change, calls };
}

test('the public hero is first; email/account modal opens only on an explicit action', () => {
    const app = providerHarness();
    let view = app.render();
    assert.equal(view.scope.type, 'main');
    assert.equal(view.hero.type, 'HomeScreen');
    assert.equal(view.modal, false);
    assert.equal(app.calls.guest, 0);
    app.change(null);
    view = app.render();
    assert.equal(view.modal, false);
    view.context.openAccount();
    view = app.render();
    assert.equal(view.modal.type, 'AuthModal');
    view.modal.props.onClose();
    assert.equal(app.render().modal, false);
    app.change({ uid: 'email-user', emailVerified: false, isAnonymous: false });
    assert.equal(app.render().modal, false);
});

test('opening a ride waits for auth, enters guest mode and preserves the typed description', async () => {
    const app = providerHarness();
    app.render(); app.change(null);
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
    app.render(); app.change(null);
    await app.render().hero.props.onExplore();
    let view = app.render();
    view.context.consumeEntry();
    const guestKey = view.scope.key, resets = app.calls.reset;
    app.change({ uid: 'guest', isAnonymous: false });
    view = app.render();
    assert.equal(view.scope.key, guestKey);
    assert.equal(app.calls.reset, resets);
    app.change({ uid: 'other-user', isAnonymous: false });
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
