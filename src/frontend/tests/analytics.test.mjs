import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { distanceBand, endedAs, EVENTS, FEATURES, rideShape, sanitize } from '../src/lib/analytics-events.mjs';
import { createTracker } from '../src/lib/tracker.mjs';

const ID = 'a'.repeat(32), OTHER = 'b'.repeat(32);
const src = new URL('../src/', import.meta.url);
const files = readdirSync(src, { recursive: true }).map(String).filter(f => /\.(jsx?|mjs)$/.test(f))
    .map(name => ({ name: name.replaceAll('\\', '/'), text: readFileSync(new URL(name.replaceAll('\\', '/'), src), 'utf8') }));

// An SDK that writes down what it is told; `ready` lets a test hold back the loading
function harness({ ready = Promise.resolve(), missing = false, broken = false } = {}) {
    const calls = [];
    const tracker = createTracker(async () => {
        calls.push(['load']);
        await ready;
        if (broken) throw new Error('blocked by an extension');
        return missing ? null : {
            begin: id => calls.push(['begin', id]), send: (name, params) => calls.push(['send', name, params]), end: () => calls.push(['end']),
        };
    });
    return { calls, tracker };
}

test('nothing is loaded, kept or sent before consent', async () => {
    const { calls, tracker } = harness();
    tracker.track('page_view', { page: 'home' });
    tracker.stop();
    assert.deepEqual(calls, []);
    await tracker.start(ID);
    assert.deepEqual(calls, [['load'], ['begin', ID]]);            // the earlier page view is not replayed
    tracker.track('page_view', { page: 'map' });
    assert.deepEqual(calls.at(-1), ['send', 'page_view', { page: 'map' }]);
});

test('only a random analytics ID starts analytics, never a uid or an email', async () => {
    const { calls, tracker } = harness();
    for (const id of [null, undefined, '', 'Xy7firebaseUid28characters00', 'rider@example.invalid', 'A'.repeat(32)]) await tracker.start(id);
    tracker.track('page_view', { page: 'map' });
    assert.deepEqual(calls, []);
});

test('events after consent wait for the SDK, and withdrawing meanwhile drops them', async () => {
    let finish;
    const { calls, tracker } = harness({ ready: new Promise(resolve => { finish = resolve; }) });
    const starting = tracker.start(ID);
    tracker.track('page_view', { page: 'map' });
    tracker.stop();
    finish(); await starting;
    assert.deepEqual(calls, [['load']]);                           // Google was never contacted
    await tracker.start(ID);
    tracker.track('route_choose', { route_kind: 'balanced' });
    assert.deepEqual(calls.slice(1), [['load'], ['begin', ID], ['send', 'route_choose', { route_kind: 'balanced' }]]);
});

test('withdrawing stops at once', async () => {
    const { calls, tracker } = harness();
    await tracker.start(ID);
    tracker.stop(); tracker.stop();
    tracker.track('page_view', { page: 'map' });
    assert.deepEqual(calls.at(-1), ['end']);
    assert.equal(calls.filter(([name]) => name === 'end').length, 1);
});

test('a second analytics ID never runs in the same page, where Google would join it to the first', async () => {
    const { calls, tracker } = harness();
    await tracker.start(ID);
    await tracker.start(OTHER);
    tracker.track('page_view', { page: 'map' });
    assert.deepEqual(calls, [['load'], ['begin', ID], ['end']]);
    await tracker.start(ID);                                       // the same rider again is fine
    assert.deepEqual(calls.at(-1), ['begin', ID]);
});

test('a blocked or missing SDK never disturbs the app', async () => {
    for (const options of [{ missing: true }, { broken: true }]) {
        const { calls, tracker } = harness(options);
        await tracker.start(ID);
        tracker.track('page_view', { page: 'map' });
        assert.deepEqual(calls, [['load']]);
    }
});

test('text, places and anything not listed cannot get into an event', () => {
    const private_ = { text: 'home to 12 Elm St', email: 'rider@example.invalid', uid: 'x', lat: 42.3601, lng: -71.0589,
        coordinates: [[-71, 42]], analytics_id: ID, ride_id: 'ride-1' };
    for (const name of Object.keys(EVENTS)) assert.deepEqual(sanitize(name, private_), {}, name);
    for (const name of Object.keys(EVENTS)) {
        for (const key of Object.keys(EVENTS[name])) {
            assert.deepEqual(sanitize(name, { [key]: 'Is my street safe?' }), {}, `${name}.${key} takes free text`);
            assert.deepEqual(sanitize(name, { [key]: { lat: 42 } }), {});
        }
    }
    assert.equal(sanitize('question', { text: 'hello' }), null);
    assert.equal(sanitize('constructor'), null);
    assert.deepEqual(sanitize('page_view'), {});
});

test('numbers are whole and limited, so none can carry a coordinate', () => {
    assert.deepEqual(sanitize('route_generate', { mode: 'scenic', outcome: 'success', ride_type: 'loop', stops: 42.3601, used_photo: true,
        route_count: 4, seconds: 12.7, distance: '5_to_10_km', in_tutorial: false }),
    { mode: 'scenic', outcome: 'success', ride_type: 'loop', stops: 10, used_photo: 1, route_count: 4, seconds: 13, distance: '5_to_10_km', in_tutorial: 0 });
    assert.deepEqual(sanitize('page_engagement', { page: 'map', seconds: Infinity }), { page: 'map' });
});

test('a ride is described by its shape and a distance band', () => {
    const place = { lat: 42.36, lng: -71.05, name: 'Home' };
    assert.deepEqual(rideShape({ origin: place, destination: place, via: [place, null], loop: null }), { ride_type: 'one_way', stops: 1 });
    assert.equal(rideShape({ origin: place, via: [], loop: { km: 20 } }).ride_type, 'loop');
    assert.deepEqual([4999, 5000, 19999, 20000, 90000].map(distanceBand), ['under_5_km', '5_to_10_km', '10_to_20_km', '20_to_40_km', 'over_40_km']);
    assert.equal(distanceBand(undefined), undefined);
});

test('one module talks to Firebase Analytics, and one starts and stops it', () => {
    const users = pattern => files.filter(f => pattern.test(f.text)).map(f => f.name);
    assert.deepEqual(users(/firebase\/analytics/), ['lib/analytics.js']);
    assert.ok(!/^import .*firebase\/analytics/m.test(files.find(f => f.name === 'lib/analytics.js').text));   // loaded after consent only
    assert.deepEqual(users(/analytics\.(start|stop)\(/), ['components/PrivacyProvider.jsx']);
    assert.deepEqual(users(/gtag|googletagmanager/), []);
});

test('every event in the code is in the schema, and every feature is reported somewhere', () => {
    const code = files.filter(f => !f.name.startsWith('lib/analytics')).map(f => f.text).join('\n');
    const sent = [...code.matchAll(/\b(?:track|timed)\('(\w+)'/g)].map(m => m[1]);
    assert.deepEqual([...new Set(sent)].sort(), Object.keys(EVENTS).sort());
    const features = [...code.matchAll(/feature: '(\w+)'/g)].map(m => m[1]);
    assert.deepEqual([...new Set(features)].sort(), [...FEATURES].sort());
});

test('the documented schema is the one in the code', () => {
    const doc = readFileSync(new URL('../../../docs/privacy-analytics.md', import.meta.url), 'utf8');
    const rows = [...doc.matchAll(/^\| `(\w+)` \| (.+?) \|/gm)].filter(([, name]) => name in EVENTS || /`page`|`outcome`/.test(name));
    const documented = Object.fromEntries(rows.map(([, name, params]) => [name, [...params.matchAll(/`(\w+)`/g)].map(m => m[1]).sort()]));
    assert.deepEqual(documented, Object.fromEntries(Object.entries(EVENTS).map(([name, params]) => [name, Object.keys(params).sort()])));
});

test('the ID and the privacy settings are in the queue before Google\'s tag loads', async () => {
    const { applyTagSettings, forgetId } = await import('../src/lib/tag-settings.mjs');
    const win = { location: { origin: 'https://cycleur.app', href: 'https://cycleur.app/contact?origin=1' } };
    const id = 'a'.repeat(32);
    const settings = applyTagSettings(win, id);
    const [command, sent] = win.dataLayer[0];
    assert.equal(Object.prototype.toString.call(win.dataLayer[0]), '[object Arguments]');      // Google ignores plain arrays
    assert.equal(command, 'set');
    assert.deepEqual(sent, settings);
    assert.equal(sent.user_id, id);
    assert.equal(sent.send_page_view, false);
    assert.equal(sent.page_location, 'https://cycleur.app/');
    assert.equal(sent.page_referrer, 'https://cycleur.app/');
    forgetId(win);
    assert.equal(win.dataLayer[1][1].user_id, null);
});

test('a deployed build has the measurement ID unless it is passed empty', async () => {
    const { readFile } = await import('node:fs/promises');
    const read = path => readFile(new URL(path, import.meta.url), 'utf8');
    assert.match(await read('../Dockerfile'), /^ARG NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID=G-[A-Z0-9]+\r?$/m);
    // An empty line, once copied to .env, would turn analytics off without a word
    assert.doesNotMatch(await read('../../../.env.example'), /^NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID=/m);
});

test('a description that fails counts, also before the API has read it; a question or a stopped message does not', () => {
    // [started, read, stopped] -> what is recorded
    for (const [started, read, stopped, outcome] of [
        [false, false, false, 'error'],         // the API is down: the first request fails
        [false, false, true, null],             // stopped while it was read
        [false, true, false, null],             // read, and not a route request
        [false, true, true, null],
        [true, true, false, 'error'],
        [true, true, true, 'cancelled'],
        [true, false, false, 'error'],          // sent without being read first
        [true, false, true, 'cancelled'],
    ]) assert.equal(endedAs({ started, read, stopped }), outcome, JSON.stringify({ started, read, stopped }));
});
