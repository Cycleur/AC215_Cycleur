import test from 'node:test';
import assert from 'node:assert/strict';
import { CHOICE_TEXT, LOOP_PICKS, earlierOf, holdsWish, isQuestion, keptReply, lengthIn, lengthReply, loopAfter, loopRange, nextStep, quoteWish, setupReply,
    shortestGuide, wishOf, withLimits } from '../src/lib/conversation.mjs';
import { originLabel } from '../src/lib/versions.mjs';

test('a length in words is found in kilometres, miles or 公里, and kept between the loop limits', () => {
    assert.deepEqual(lengthIn('20 km'), { km: 20, only: true });
    assert.deepEqual(lengthIn('about 20km please'), { km: 20, only: true });
    assert.deepEqual(lengthIn('a 10 mile loop'), { km: 16, only: true });
    assert.deepEqual(lengthIn('骑20公里左右'), { km: 20, only: true });
    assert.deepEqual(lengthIn('12.5 kilometres along the river'), { km: 13, only: false });
    assert.deepEqual(lengthIn('a 200 km ride'), { km: 60, only: true });
    assert.deepEqual(lengthIn('1 km'), { km: 3, only: true });
    assert.equal(lengthIn('a shady ride along the river'), null);
    assert.equal(lengthIn('5 minutes from home'), null);              // "mi" only as a word of its own
    assert.equal(lengthIn(''), null);
});

test('words sent before the points are set: a question waits for the route, a wish for the points', () => {
    for (const q of ['what about the weather', 'Will it rain?', 'weather?', '今天会下雨吗', '要骑多久']) assert.equal(isQuestion(q), true, q);
    for (const w of ['a shady ride along the river', 'quiet streets please', '沿着河边骑']) assert.equal(isQuestion(w), false, w);
    assert.match(setupReply('what about the weather'), /^I don't know where you'll ride yet, so I can't answer that now\. I'll keep your question/);
    assert.match(setupReply('a shady ride'), /^Noted: I'll plan your ride around that/);
    assert.match(setupReply('', true), /photo/);
    for (const reply of [setupReply('what about the weather'), setupReply('trees')]) assert.ok(!reply.includes('Got it'));
    assert.equal(lengthReply(20, 'slider'), 'Set the loop to about 20 km.');
    assert.match(lengthReply(20, 'loop'), /when you choose the loop's length/);
    assert.match(lengthReply(20, null), /Same as start/);
});

test('the Next line follows the points: a place to pass first, then the destination; with every point set there is no Confirm', () => {
    const setup = { stage: 'setup', origin: true, destination: false, loop: false, emptyStop: 1, stops: 0, round: null };
    assert.match(nextStep({ ...setup, origin: false }), /^Tap the map to set where you start/);
    assert.match(nextStep(setup), /^Tap the map to drop a place you'd like to pass on the way \(recommended\), then your destination/);
    assert.match(nextStep({ ...setup, emptyStop: 0, stops: 1 }), /^Now tap the map for your destination.*Same as start/);
    assert.equal(nextStep({ ...setup, destination: true }), null);      // the shortest route is being found by itself
    const loop = { ...setup, loop: true };
    assert.equal(nextStep(loop), null);                                 // the loop's card asks at once
    assert.equal(nextStep({ ...loop, round: 'asked' }), null);
    assert.equal(nextStep({ ...loop, round: 'loop', emptyStop: 0 }), null);
    assert.match(nextStep({ ...loop, round: 'stop' }), /^Tap the map to drop the place to pass in stop 1, or search for it, and I'll find a loop through it and back/);
    assert.equal(nextStep({ ...loop, emptyStop: 0, stops: 1 }), null);  // a loop through the stops is being found
    for (const s of [setup, loop, { ...loop, round: 'stop' }]) assert.ok(!/Confirm/.test(nextStep(s) || ''));
});

test('after the shortest route, the routes and a tick, the Next line says what is missing; a kept question is named', () => {
    assert.match(nextStep({ stage: 'shortest' })[0], /^Tell me what you'd like to ride past/);
    assert.match(nextStep({ stage: 'shortest', kept: 'Will it rain?' })[1], /tick one, and I'll answer “Will it rain\?”/);
    // a description waiting for "Plan my ride": quoted, and the points can still move
    const go = nextStep({ stage: 'shortest', go: quoteWish('quiet streets with trees'), goKind: 'pending' });
    assert.equal(go[0], 'Points look right? Press Plan my ride and I\'ll plan routes for “quiet streets with trees”.');
    assert.match(go[1], /move the points, or add to what you asked for/);
    assert.match(nextStep({ stage: 'shortest', go: quoteWish('', true), goKind: 'reuse' })[0], /for your photo\.$/);
    assert.match(nextStep({ stage: 'shortest', go: 'x', goKind: 'reuse' })[1], /describe a different ride/);
    const routes = nextStep({ stage: 'routes' });
    assert.equal(routes.length, 2);
    assert.match(routes[0], /tick ✓/);
    assert.match(routes[1], /new set/);
    assert.match(nextStep({ stage: 'routes', kept: 'Will it rain?' })[0], /and I'll answer “Will it rain\?” for it/);
    assert.match(nextStep({ stage: 'ticked' }), /Untick it to plan a new set/);
});

test('a question that needs a route says so first, and that it is kept', () => {
    assert.match(keptReply('weather', false), /^I can check the weather once you've ticked a route: it depends on where you ride\. I've kept your question/);
    assert.match(keptReply('time', true), /^I can check how long it takes once you tick one of these routes/);
    assert.match(keptReply('unknown', true), /^I can check that/);
});

test('the loop round: a place to pass is offered first; the slider range', () => {
    assert.deepEqual(Object.keys(LOOP_PICKS), ['stop', 'loop']);
    assert.equal(loopRange(12), 'about 12 km (10–14 km)');
});

test('the shortest route guide and the choice card are fixed text', () => {
    assert.equal(shortestGuide(3200, false), 'The shortest route is 3.2 km.');
    assert.equal(shortestGuide(15240, true), 'The loop is 15.2 km.');
    assert.match(CHOICE_TEXT, /none is ticked/);
});

test('a wish understood is sent back as it is, with only the fields the API takes', () => {
    const understood = { type: 'understood', intent: 'wish', builds_on: true, next: 'confirm', used_fallback: false, intensity: 0.7,
        weights: [{ dimension: 'water_access', reason: 'water', weight: 1 }], must_have: ['water_access'], length: 'shorter', unsupported: [] };
    assert.deepEqual(wishOf(understood), { weights: [{ dimension: 'water_access', reason: 'water', weight: 1 }], must_have: ['water_access'], length: 'shorter' });
    assert.equal(wishOf(understood, 'same').length, 'same');
    assert.deepEqual(wishOf({ weights: [{ dimension: 'grassland', weight: 0.5 }] }).weights, [{ dimension: 'grassland', reason: '', weight: 0.5 }]);
    assert.deepEqual(earlierOf('shady → shorter', { weights: understood.weights, must_have: [] }),
        { earlier_text: 'shady → shorter', earlier: { weights: understood.weights, must_have: [] } });
});

test('the limits a set was planned with replace the ones asked for; a loop takes its new length', () => {
    const settings = { score_source: 'live', max_detour: 0.4, max_extra_m: 3000 };
    assert.deepEqual(withLimits(settings, { max_detour: 0.2, max_extra_m: 1500, loop_m: null }), { score_source: 'live', max_detour: 0.2, max_extra_m: 1500 });
    assert.deepEqual(withLimits(settings, null), settings);
    const loop = { origin: { lat: 1, lng: 2 }, destination: null, via: [], loop: { km: 20 } };
    assert.deepEqual(loopAfter(loop, { loop_m: 15000 }).loop, { km: 15 });
    assert.equal(loopAfter(loop, { loop_m: 20000 }), loop);
    assert.equal(loopAfter({ ...loop, via: [{ lat: 3, lng: 4 }] }, { loop_m: 15000 }).loop.km, 20);
    const route = { origin: { lat: 1, lng: 2 }, destination: { lat: 3, lng: 4 }, via: [], loop: null };
    assert.equal(loopAfter(route, { loop_m: null, max_detour: 0.2 }), route);
});

test('a new set for a change to an earlier version says where it came from', () => {
    const numberOf = id => ({ a: 'v1', b: 'v2' })[id];
    assert.equal(originLabel({ kind: 'plan', from: 'a', chain: 'shady' }, numberOf), 'new set from v1');
    assert.equal(originLabel({ kind: 'plan', from: 'a' }, numberOf), 'described again');
});

test('a description sent before the points waits for Plan my ride when it holds a wish; questions alone go on', () => {
    assert.equal(holdsWish('quiet streets with trees', null), true);
    assert.equal(holdsWish('Will it rain?', null), false);
    assert.equal(holdsWish('Will it rain?\nalong the river please', null), true);
    assert.equal(holdsWish('', { thumb: 'x' }), true);
    assert.equal(holdsWish('', null), false);
    assert.equal(quoteWish('  quiet\nstreets  ', null), '“quiet streets”');
    assert.equal(quoteWish('a'.repeat(80), null).length, 60);      // 57 letters, an ellipsis and the quotes
    assert.equal(quoteWish('trees', { thumb: 'x' }), '“trees” and your photo');
});
