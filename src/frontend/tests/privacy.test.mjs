import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import React from 'react';
import * as privacy from '../src/lib/privacy.mjs';

const { allowedId, choiceWords, erasureWords, offKey, POLICY_VERSION, shouldAsk } = privacy;
const ID = 'a'.repeat(32);
const answered = (status, version = POLICY_VERSION) => ({ policy_version: version, research: { status: 'disabled' },
    analytics: { status, decided_at: status === 'unset' ? null : '2026-12-25T12:00:00+00:00', analytics_id: status === 'granted' ? ID : null } });

test('the browser and the API ask about the same policy', () => {
    const api = readFileSync(new URL('../../api-service/api/privacy_store.py', import.meta.url), 'utf8');
    assert.equal(api.match(/^POLICY_VERSION = "(.+)"/m)[1], POLICY_VERSION);
});

test('analytics are allowed only by a stored yes to this policy', () => {
    assert.equal(allowedId(answered('granted')), ID);
    assert.equal(allowedId(answered('granted'), true), null);           // a "no" from this browser wins
    assert.equal(allowedId(answered('granted', '2020-01-01')), null);
    for (const value of [null, undefined, {}, answered('unset'), answered('denied'), answered('withdrawn')]) assert.equal(allowedId(value), null);
});

test('the question is asked once, and not before the answer is known', () => {
    assert.equal(shouldAsk(null), false);
    assert.equal(shouldAsk(answered('unset')), true);
    assert.equal(shouldAsk(answered('unset'), true), false);
    for (const status of ['granted', 'denied', 'withdrawn']) assert.equal(shouldAsk(answered(status)), false);
});

test('Settings says what was chosen, when, and for which policy', () => {
    assert.match(choiceWords(answered('granted')), /^Allowed on Dec 25, 2026, policy version 2026-12-26\.$/);
    assert.match(choiceWords(answered('withdrawn')), /^Turned off on/);
    assert.match(choiceWords(answered('unset')), /not chosen/);
    assert.match(choiceWords(null), /until your choice has loaded/);
    assert.match(choiceWords(answered('granted'), true), /not been saved/);
});

// Runs PrivacyProvider with a small stand-in for React's hooks, a fake API and a recording tracker
function provider(api, stored = {}) {
    const { transformSync } = createRequire(import.meta.url)('next/dist/build/swc');
    const { code } = transformSync(readFileSync(new URL('../src/components/PrivacyProvider.jsx', import.meta.url), 'utf8'), {
        jsc: { parser: { syntax: 'ecmascript', jsx: true }, transform: { react: { runtime: 'automatic' } } }, module: { type: 'commonjs' } });
    const slots = [], events = [], listeners = {};
    let cursor = 0, effects = [];
    const same = (a, b) => a && b && a.every((v, i) => Object.is(v, b[i]));
    const hooks = { ...React,
        useState(initial) { const i = cursor++; if (!(i in slots)) slots[i] = initial; return [slots[i], v => { slots[i] = v; }]; },
        useRef(initial) { return slots[cursor] ??= { current: initial }, slots[cursor++]; },
        useMemo(make, deps) { const i = cursor++; if (!same(slots[i]?.deps, deps)) slots[i] = { deps, value: make() }; return slots[i].value; },
        useCallback(fn, deps) { return hooks.useMemo(() => fn, deps); },
        useLayoutEffect(run, deps) { return hooks.useEffect(run, deps); },
        useEffect(run, deps) { const i = cursor++, old = slots[i]; if (same(old?.deps, deps)) return; const now = slots[i] = { deps }; effects.push(() => { old?.clean?.(); now.clean = run(); }); },
    };
    const localStorage = { getItem: k => stored[k] ?? null, setItem: (k, v) => { stored[k] = v; }, removeItem: k => { delete stored[k]; } };
    const window = { addEventListener: (n, f) => { listeners[n] = f; }, removeEventListener: n => { delete listeners[n]; } };
    const imports = {
        react: hooks, '@/lib/privacy.mjs': privacy, './ConsentBanner': 'ConsentBanner', './AuthProvider': { useAuth: () => ({ user: { uid: 'rider' } }) },
        '@/services/DataService': api, '@/lib/analytics': { analytics: { start: id => events.push('start:' + id), stop: () => events.push('stop') } },
    };
    const loaded = { exports: {} };
    new Function('require', 'module', 'exports', 'localStorage', 'window', code)(n => imports[n] ?? createRequire(import.meta.url)(n), loaded, loaded.exports, localStorage, window);
    const render = () => {
        cursor = 0;
        const tree = loaded.exports.default({ children: 'app' });
        const run = effects; effects = []; run.forEach(e => e());
        return { ...tree.props.value, banner: tree.props.children[1] };
    };
    const settle = async () => { render(); await new Promise(resolve => setImmediate(resolve)); return render(); };
    return { events, stored, settle, focus: () => listeners.focus(), otherTab: (key, newValue) => listeners.storage({ key, newValue }), unmount: () => slots.forEach(s => s?.clean?.()) };
}

test('a rider who has not answered is asked; allowing starts analytics with the ID from the server', async () => {
    const sent = [];
    const app = provider({ Privacy: async () => answered('unset'), SetConsent: async (...args) => { sent.push(args); return answered('granted'); } });
    let view = await app.settle();
    assert.equal(view.banner.type, 'ConsentBanner');
    assert.ok(!app.events.some(e => e.startsWith('start')));
    await view.banner.props.onChoose(true);
    view = await app.settle();
    assert.equal(view.banner, false);
    assert.equal(view.analyticsOn, true);
    assert.deepEqual(sent, [['granted', POLICY_VERSION, 'rider']]);
    assert.equal(app.events.at(-1), 'start:' + ID);
    app.unmount();
    assert.equal(app.events.at(-1), 'stop');                              // signing out or deleting the account
});

test('analytics start before the pages inside report themselves', () => {
    // A child's effects run before its parent's, so a plain effect here lost the first page view
    const source = readFileSync(new URL('../src/components/PrivacyProvider.jsx', import.meta.url), 'utf8');
    assert.match(source, /useLayoutEffect\(\(\) => \{ if \(id\) analytics\.start\(id\)/);
});

test('analytics stay off when the stored choice cannot be read', async () => {
    const app = provider({ Privacy: async () => { throw new Error('offline'); } });
    const view = await app.settle();
    assert.equal(view.analyticsOn, false);
    assert.equal(view.banner, false);
    assert.ok(!app.events.some(e => e.startsWith('start')));
});

test('a withdrawal that cannot be saved still stops analytics, and is sent again later', async () => {
    let online = false;
    const api = { Privacy: async () => answered('granted'), SetConsent: async () => { if (!online) throw new Error('offline'); return answered('withdrawn'); } };
    const app = provider(api);
    let view = await app.settle();
    assert.equal(view.analyticsOn, true);
    const saving = view.choose(false);
    assert.equal(app.events.at(-1), 'stop');                              // before the server has answered
    await assert.rejects(saving, /offline/);
    view = await app.settle();
    assert.equal(view.analyticsOn, false);
    assert.ok(app.stored[offKey('rider')]);

    const reloaded = provider(api, app.stored);                           // the server still says yes; this browser stays off
    view = await reloaded.settle();
    assert.equal(view.analyticsOn, false);
    assert.ok(!reloaded.events.some(e => e.startsWith('start')));
    online = true;
    reloaded.focus();
    view = await reloaded.settle();
    assert.equal(view.privacy.analytics.status, 'withdrawn');
    assert.deepEqual(app.stored, {});
});

test('turning analytics off on another device applies on returning to this one', async () => {
    let status = 'granted';
    const app = provider({ Privacy: async () => answered(status) });
    assert.equal((await app.settle()).analyticsOn, true);
    status = 'withdrawn';
    app.focus();
    assert.equal((await app.settle()).analyticsOn, false);
    assert.equal(app.events.at(-1), 'stop');
});

test('turning analytics off in another tab stops this one at once, whatever this one was loading', async () => {
    let status = 'granted', release = null;
    const app = provider({ Privacy: async () => { const now = answered(status); if (release) await release; return now; } });
    assert.equal((await app.settle()).analyticsOn, true);
    app.otherTab('cycleur-theme', '1');                                   // some other setting
    app.otherTab(offKey('another-rider'), '1');
    assert.ok(app.events.at(-1).startsWith('start'));
    let finish; release = new Promise(resolve => { finish = resolve; });
    app.focus();                                                          // reading the old "yes" when the other tab says no
    app.otherTab(offKey('rider'), '1');
    assert.equal(app.events.at(-1), 'stop');
    finish(); release = null;
    assert.equal((await app.settle()).analyticsOn, false);
    status = 'withdrawn';
    app.otherTab(offKey('rider'), null);                                  // saved by the other tab
    const view = await app.settle();
    assert.equal(view.privacy.analytics.status, 'withdrawn');
    assert.equal(view.off, false);
});

test('Settings says how deleting the old analytics is going, and never more than is known', () => {
    const erasure = status => erasureWords({ analytics: { erasure: status && { status, completed_at: status === 'completed' ? '2026-12-30T12:00:00+00:00' : null } } });
    assert.equal(erasureWords(answered('withdrawn')), null);
    assert.equal(erasure(null), null);
    assert.match(erasure('pending'), /queued/);
    assert.match(erasure('failed'), /tried again/);
    assert.match(erasure('completed'), /from our records on Dec 30, 2026\. Google has accepted/);
});

test('the policy page is complete, names every provider and shows no blanks', async () => {
    const { POLICY } = await import('../src/lib/privacy-policy.mjs');
    assert.equal(POLICY.length, 11);
    for (const { title, body } of POLICY) assert.ok(title && body.length && body.every(parts => parts.length <= 2 && parts.every(Boolean)));
    const text = JSON.stringify(POLICY.map(({ title, body }) => [title, ...body.flat()]).flat());
    assert.doesNotMatch(text.slice(1, -1), /[[\]]|to be confirmed|proposed|draft|checklist/i);
    assert.match(text, /backups for up to 30 days/);
    for (const needed of ['Gemini', 'Google Places', 'TomTom', 'Open-Meteo', 'Sunsethue', 'Mapillary', 'OpenFreeMap', 'Esri', 'contact@cycleur.app']) assert.ok(text.includes(needed), needed);
});
