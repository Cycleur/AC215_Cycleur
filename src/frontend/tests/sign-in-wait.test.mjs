import test from 'node:test';
import assert from 'node:assert/strict';
import { STUCK, waitForSignIn } from '../src/lib/sign-in-wait.mjs';

// A page whose visibility the test changes, with the events it sends
function page(state = 'visible') {
    const listeners = new Map();
    const target = () => ({
        addEventListener: (name, callback) => listeners.set(name, callback),
        removeEventListener: name => listeners.delete(name),
    });
    const doc = { ...target(), visibilityState: state };
    const view = target();
    return { doc, view, listeners, show() { doc.visibilityState = 'visible'; listeners.get('visibilitychange')?.(); } };
}

test('a sign-in that settles in time passes through, and its listeners are removed', async () => {
    const p = page();
    assert.equal(await waitForSignIn(Promise.resolve('user'), { doc: p.doc, view: p.view, wait: 1000 }), 'user');
    assert.equal(p.listeners.size, 0);
    const closed = Object.assign(new Error('closed'), { code: 'auth/popup-closed-by-user' });
    await assert.rejects(waitForSignIn(Promise.reject(closed), { doc: p.doc, view: p.view }), closed);
});

test('a sign-in that never settles gives the buttons back with STUCK', async () => {
    const p = page();
    await assert.rejects(waitForSignIn(new Promise(() => {}), { doc: p.doc, view: p.view, wait: 10 }), { code: STUCK });
    assert.equal(p.listeners.size, 0);
});

test('coming back to the page (from the sign-in tab) shortens the wait to the grace', async () => {
    const p = page('hidden');
    const started = Date.now();
    const waiting = waitForSignIn(new Promise(() => {}), { doc: p.doc, view: p.view, wait: 60000, grace: 20 });
    p.show();
    await assert.rejects(waiting, { code: STUCK });
    assert.ok(Date.now() - started < 5000);
});

test('a sign-in finishing within the grace after coming back still succeeds', async () => {
    const p = page('hidden');
    let finish;
    const waiting = waitForSignIn(new Promise(resolve => { finish = resolve; }), { doc: p.doc, view: p.view, wait: 60000, grace: 1000 });
    p.show();
    finish('user');
    assert.equal(await waiting, 'user');
});
