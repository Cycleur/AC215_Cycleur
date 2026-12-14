import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DEMO, TOUR, advance, fillOf, forPhone, indexOf, near, progressOf, sameWords, settle, shouldOffer, textOf, tourWords, typingDelays } from '../src/lib/tutorial.mjs';

const blank = { narrow: false, origin: false, stop: false, loop: false, km: null, photo: false, sent: false, progress: '', result: false,
    pinned: false, viewer: false, noShots: false, chosen: false, answered: false, refined: false, versions: 1, compare: null, tweak: null };
const compare = { text: 'Next to the shortest way…', caption: 'How well each fits your wish', rows: [], box: [[0, 0], [1, 1]] };

test('the tour has no step for the map menus at the top right, and every step is known', () => {
    assert.deepEqual(TOUR.map(s => s.id), ['welcome', 'sidebar', 'dock', 'start', 'stop', 'loop', 'shortest', 'photo', 'describe', 'scoring',
        'routes', 'compare', 'photos', 'look', 'tick', 'ask', 'refine', 'changed', 'versions', 'finish']);
    assert.ok(!TOUR.some(s => s.spot.some(sel => /map-bar|map-controls|mb-/.test(sel))));
    for (const s of TOUR) assert.ok(s.kind === 'do' ? s.done : true, `${s.id} says when it is done`);
});

test('a step that is done goes on by itself; Next steps wait for Next', () => {
    const start = indexOf('start');
    assert.equal(advance(start, blank), start);
    assert.equal(advance(start, { ...blank, origin: true }), indexOf('stop'));
    assert.equal(advance(indexOf('dock'), blank), indexOf('dock'));
    assert.equal(advance(indexOf('scoring'), { ...blank, result: true }), indexOf('routes'));
});

test('ask stays once done, with its own words, so the answer can be read', () => {
    const ask = TOUR[indexOf('ask')];
    assert.equal(advance(indexOf('ask'), { ...blank, answered: true }), indexOf('ask'));
    assert.match(textOf(ask, { ...blank, answered: true }, false), /answer is in the conversation/);
    assert.equal(textOf(ask, blank, true), ask.busy);
    assert.equal(textOf(ask, blank, false), ask.body);
});

test('the fine-tune goes on by itself to what it changed, then to the versions', () => {
    const refine = TOUR[indexOf('refine')];
    assert.match(refine.title, /Fine-tune/);
    assert.match(textOf(refine, blank, true), /Fine-tuning/);
    const tweak = { ...compare, text: 'The fine-tune changed 2.9 km of your 29.2 km loop…' };
    assert.equal(advance(indexOf('refine'), { ...blank, refined: true, tweak, versions: 2 }), indexOf('changed'));
    assert.equal(textOf(TOUR[indexOf('changed')], { ...blank, tweak }, false), tweak.text);
    assert.equal(TOUR[indexOf('changed')].compare, 'tweak');
    // nothing changed worth showing (or no better route found): straight on
    assert.equal(advance(indexOf('refine'), { ...blank, refined: true, versions: 2 }), indexOf('versions'));
    assert.equal(advance(indexOf('refine'), { ...blank, refined: true, versions: 1 }), indexOf('finish'));
});

test('after the routes, the best match is set against the shortest way', () => {
    assert.equal(advance(indexOf('routes'), { ...blank, pinned: true, compare }), indexOf('compare'));
    const step = TOUR[indexOf('compare')];
    assert.equal(step.compare, 'compare');
    assert.equal(textOf(step, { ...blank, compare }, false), compare.text);
    assert.equal(settle(indexOf('compare'), { ...blank, compare }), indexOf('compare'));
});

test('the versions step lights the versions a route was built from as one, and its versions can be clicked', () => {
    const step = TOUR[indexOf('versions')];
    assert.equal(step.spot[0], '.lineage');
    assert.deepEqual(step.open, ['.lineage .lineage-chip']);
    assert.ok(step.open.every(sel => step.spot.includes(sel)));
});

test('when the routes are first shown the list is lit as one, and only Best match in it can be clicked', () => {
    const step = TOUR[indexOf('routes')];
    assert.equal(step.spot[0], '.route-list');
    assert.ok(!step.every && !step.whole);
    assert.deepEqual(step.open, ['.route-row[data-kind="preferred"] .route-main']);
    assert.ok(step.open.every(sel => step.spot.includes(sel)));
    assert.match(step.body, /click Best match/);
});

test('every part a step lets the rider press is one of its spots', () => {
    for (const s of TOUR) for (const sel of s.open || []) assert.ok(s.spot.includes(sel), `${s.id}: ${sel}`);
    assert.deepEqual(TOUR[indexOf('compare')].spot, ['.tour-trace']);
    assert.deepEqual(TOUR[indexOf('changed')].spot, ['.tour-trace']);
});

test('the demo words count as the demo words whatever the case, spacing and punctuation', () => {
    assert.equal(sameWords(`${DEMO.text}.`, DEMO.text), true);
    assert.equal(sameWords(`  ${DEMO.text.toLowerCase()} !`, DEMO.text), true);
    assert.equal(sameWords('A quiet ride along the water', DEMO.text), false);
});

test('steps left out: the sidebar on a phone, street photos when the route has none, versions when nothing changed', () => {
    assert.equal(settle(indexOf('sidebar'), { ...blank, narrow: true }), indexOf('dock'));
    assert.equal(advance(indexOf('routes'), { ...blank, pinned: true, noShots: true }), indexOf('tick'));
    assert.equal(advance(indexOf('routes'), { ...blank, pinned: true }), indexOf('photos'));
    assert.equal(advance(indexOf('compare'), { ...blank, pinned: true, compare }), indexOf('compare'));
    assert.equal(settle(indexOf('versions'), { ...blank, versions: 1 }), indexOf('finish'));
    assert.equal(settle(indexOf('versions'), { ...blank, versions: 2 }), indexOf('versions'));
});

test('the shortest step waits for the route and then says how long it is', () => {
    const step = TOUR[indexOf('shortest')];
    assert.equal(step.wait(blank), true);
    assert.match(textOf(step, blank, false), /Finding/);
    assert.equal(step.wait({ ...blank, km: 41 }), false);
    assert.match(textOf(step, { ...blank, km: 41 }, false), /41 km/);
});

test('offered once, to a rider whose rides are in and none', () => {
    assert.equal(shouldOffer({ seen: false, loaded: true, rides: 0 }), true);
    assert.equal(shouldOffer({ seen: true, loaded: true, rides: 0 }), false);
    assert.equal(shouldOffer({ seen: false, loaded: false, rides: 0 }), false);
    assert.equal(shouldOffer({ seen: false, loaded: true, rides: 3 }), false);
});

test('progress counts the steps after the welcome', () => {
    assert.deepEqual(progressOf(0), { n: 0, total: TOUR.length - 1 });
    assert.deepEqual(progressOf(TOUR.length - 1), { n: TOUR.length - 1, total: TOUR.length - 1 });
});

test('a tap counts within 40 m of the place asked for', () => {
    assert.equal(near({ lat: DEMO.start.lat + 0.0002, lng: DEMO.start.lng }, DEMO.start), true);
    assert.equal(near({ lat: DEMO.start.lat + 0.002, lng: DEMO.start.lng }, DEMO.start), false);
    assert.equal(near(null, DEMO.start), false);
});

// ---- the phone's layout of the same steps
const phone = id => forPhone(TOUR[indexOf(id)]);

test('on a phone every step docks its card, and the steps on the map put the conversation away and dock at the bottom', () => {
    for (const step of TOUR) assert.ok(['centre', 'top', 'bottom', 'above', 'below'].includes(forPhone(step).dock), step.id);
    for (const id of ['start', 'stop', 'loop', 'shortest', 'compare', 'photos', 'changed']) {
        assert.equal(phone(id).sheet, 'away', id);
        assert.equal(phone(id).dock, 'bottom', id);
    }
    // the steps about the conversation open it half way and put the card above it; what they are about is lit by itself,
    // as on a computer (a route's card, the button, the message box), and the answer, once in, with the whole conversation
    for (const id of ['routes', 'tick', 'ask', 'refine', 'versions']) {
        assert.equal(phone(id).sheet, 'half', id);
        assert.equal(phone(id).dock, 'top', id);
        assert.ok(!phone(id).spot.includes('.mobile-sheet'), id);
    }
    assert.deepEqual(phone('routes').spot, ['.route-list li[data-kind="preferred"]']);
    assert.deepEqual(phone('ask').spot, ['.mobile-sheet .composer']);
    // once the words are sent the whole conversation is lit, to read the answer as it comes
    for (const id of ['ask', 'refine']) assert.deepEqual(phone(id).sentSpot, ['.mobile-sheet'], id);
});

test('the words are typed into the message box, on a phone and on a computer alike, with no choices on the card', () => {
    for (const step of [TOUR[indexOf('describe')], phone('describe')]) assert.equal(fillOf(step), DEMO.text);
    for (const step of [TOUR[indexOf('ask')], phone('ask')]) assert.equal(fillOf(step), DEMO.questions[0]);
    for (const step of [TOUR[indexOf('refine')], phone('refine')]) assert.equal(fillOf(step), DEMO.refine);
    for (const step of TOUR) assert.equal(step.chips, undefined, step.id);
    // on a phone the message box is lit, and ↑ in it is what to tap
    for (const id of ['describe', 'ask', 'refine']) {
        assert.deepEqual(phone(id).press, ['.mobile-sheet .send'], id);
        assert.deepEqual(phone(id).spot, ['.mobile-sheet .composer'], id);
    }
    // on a computer the message box is what can be pressed (Enter sends)
    for (const id of ['describe', 'ask', 'refine']) assert.deepEqual(TOUR[indexOf(id)].open, ['.dock .composer'], id);
});

test('the tour types about 30 letters a second, a beat longer after a word, and the same way every time', () => {
    const delays = typingDelays(DEMO.text);
    assert.equal(delays.length, DEMO.text.length);
    assert.equal(delays[0], 0);
    assert.deepEqual(typingDelays(DEMO.text), delays);
    const total = delays.reduce((a, b) => a + b, 0);
    assert.ok(total > 1200 && total < 3000, `${total} ms`);
    const after = DEMO.text.indexOf(' ') + 1;
    assert.ok(delays[after] >= 54, 'after a space');
});

test('words the tour typed are known as its own, whole or part way; the rider\'s are not', () => {
    assert.equal(tourWords(DEMO.text), true);
    assert.equal(tourWords(DEMO.questions[0].slice(0, 12)), true);
    assert.equal(tourWords(`${DEMO.refine}.`), true);
    assert.equal(tourWords('Somewhere with hills'), false);
    assert.equal(tourWords(''), false);
});

test('on a phone what can be pressed is what is lit, and the steps keep their place in the tour and their checks', () => {
    for (const step of TOUR) {
        const p = forPhone(step);
        assert.deepEqual(p.open, p.press, step.id);
        assert.equal(p.id, step.id);
        assert.equal(p.kind, step.kind);
        assert.equal(p.done, step.done);
    }
    assert.deepEqual(phone('tick').press, ['.route-list li[data-selected] .mobile-route-choose']);
    assert.deepEqual(phone('routes').press, ['.route-list li[data-kind="preferred"] > button:first-child']);
    assert.deepEqual(phone('finish').spot, ['.menu-button']);
});
