import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { firstLine, latestBatch, newsLine, restingDetent, rubberBand, sheetHeights, sizesFor } from '../src/lib/mobile-layout.mjs';

function fakeClock() {
    let id = 0;
    const pending = new Map();
    return { pending, setTimeout: fn => { pending.set(++id, fn); return id; }, clearTimeout: id => pending.delete(id),
        tick() { const tasks = [...pending.values()]; pending.clear(); tasks.forEach(fn => fn()); } };
}

test('mobile snapshots retain every cell and the final flush cannot be overwritten by an older timer', () => {
    const clock = fakeClock(), seen = [];
    const batch = latestBatch(value => seen.push(value), 300, clock);
    batch.push({ a: 0 });
    const stale = [...clock.pending.values()][0];
    batch.push({ a: 0, b: null });
    assert.equal(clock.pending.size, 1);
    clock.tick();
    assert.deepEqual(seen, [{ a: 0, b: null }]);
    batch.push({ a: 0, b: null, c: 0.8 });
    batch.flush({ a: 0, b: null, c: 1, d: 0.4 });
    stale(); clock.tick();
    assert.deepEqual(seen.at(-1), { a: 0, b: null, c: 1, d: 0.4 });
    assert.equal(seen.length, 2);
});

test('reset or history restoration invalidates queued scores from the old ride', () => {
    const clock = fakeClock(), seen = [];
    const batch = latestBatch(value => seen.push(value), 300, clock);
    batch.push({ oldRide: 1 });
    const stale = [...clock.pending.values()][0];
    batch.cancel();
    batch.flush({ historicalRide: 0.5 });
    stale(); clock.tick();
    assert.deepEqual(seen, [{ historicalRide: 0.5 }]);
});

test('the conversation is closed, half the screen, or as tall as what is in it under the ride\'s points', () => {
    // a long conversation: all three, the highest just under the points (bottom 796, points end at 70)
    const long = sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 2000, layout: 796 });
    assert.deepEqual(long, { closed: 110, half: 398, full: 726 });
    assert.deepEqual(sizesFor(long), ['closed', 'half', 'full']);
    // a few lines: one open height, as tall as they need (half would be the same, or hide almost nothing)
    const few = sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 240, layout: 796 });
    assert.equal(few.full, 240);
    assert.equal(few.half, 240);
    assert.deepEqual(sizesFor(few), ['closed', 'full']);
    assert.deepEqual(sizesFor(sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 420, layout: 796 })), ['closed', 'full']);
    // nothing more than the closed card shows: it does not open
    assert.deepEqual(sizesFor(sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 120, layout: 796 })), ['closed']);
});

test('opened while typing it fills the screen between the ride\'s points and the keyboard', () => {
    // the keyboard up to y 430: the card's foot 8px above it
    const h = sheetHeights({ bottom: 422, clear: 70, closed: 160, open: 2000, layout: 796 });
    assert.equal(h.full, 352);
    // never shorter than closed, even on a short screen
    assert.equal(sheetHeights({ bottom: 200, clear: 70, closed: 160, open: 2000, layout: 400 }).full, 160);
});

test('the closed card says what is happening, else the newest thing said', () => {
    assert.deepEqual(newsLine({ pending: true }), { text: 'Thinking…', busy: true });
    assert.deepEqual(newsLine({ phase: 'running', said: 'Noted.' }), { text: 'Planning your routes…', busy: true });
    assert.deepEqual(newsLine({ phase: 'done', failure: 'No route found.\nTry again.' }), { text: 'No route found.', warn: true });
    assert.deepEqual(newsLine({ phase: 'done', said: '**Yes**, it is [mostly flat](http://x).\n\nMore', routes: 3 }), { text: 'Yes, it is mostly flat.' });
    assert.deepEqual(newsLine({ phase: 'done', routes: 3 }), { text: '3 routes ready' });
    assert.deepEqual(newsLine({ phase: 'done', routes: 3, chosen: 'Balanced' }), { text: 'Balanced route chosen' });
    assert.deepEqual(newsLine({ phase: 'ready', guide: 'The shortest route is 1.6 km.' }), { text: 'The shortest route is 1.6 km.' });
    assert.equal(newsLine({ phase: 'idle' }), null);
    assert.equal(firstLine('- one\n- two'), 'one');
});

const source = readFileSync(new URL('../src/components/HexField.js', import.meta.url), 'utf8')
    .replace(/^import .*;\r?\n/gm, '').replace('export const HexField', 'const HexField');
function field() {
    let frames = 0, cancelled = 0, settled = 0, updates = 0;
    const sandbox = { L: { Renderer: { extend: definition => definition } }, performance: { now: () => 100 },
        requestAnimationFrame: () => ++frames, cancelAnimationFrame: () => cancelled++, matchColor: () => '#fff', settleTime: () => 1 };
    vm.runInNewContext(source + '\nthis.definition = HexField;', sandbox);
    const renderer = Object.assign({}, sandbox.definition, { _map: {}, _mode: 'scan', _raf: 12,
        options: { onSettled: () => settled++ }, _update: () => updates++ });
    return { renderer, stats: () => ({ frames, cancelled, settled, updates }) };
}

test('covering the map stops canvas scheduling, but heat still settles exactly once', () => {
    const { renderer, stats } = field();
    renderer.setPresentation({ paused: true, simplified: true });
    renderer.setMode('settle');
    renderer.setMode('hidden');
    renderer._kick();
    assert.equal(stats().frames, 0);
    assert.equal(stats().settled, 1);
    assert.equal(renderer._mode, 'hidden');
    renderer.setPresentation({ paused: false, simplified: true });
    assert.equal(stats().updates, 1);
    assert.equal(stats().frames, 1);
});

test('switching to the static renderer finishes a pending animated settle', () => {
    const { renderer, stats } = field();
    renderer._mode = 'settle';
    renderer.setPresentation({ paused: false, simplified: true });
    assert.equal(stats().settled, 1);
    assert.equal(renderer._mode, 'hidden');
});

test('let go slowly, the card settles on the nearest height; never in between', () => {
    const h = sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 2000, layout: 796 }), all = ['closed', 'half', 'full'];
    assert.equal(restingDetent(250, 0, h, all), 'closed');
    assert.equal(restingDetent(300, 0, h, all), 'half');
    assert.equal(restingDetent(560, 0, h, all), 'half');
    assert.equal(restingDetent(570, 0, h, all), 'full');
});

test('a flick goes on at least one height its way, a hard one further', () => {
    const h = sheetHeights({ bottom: 796, clear: 70, closed: 110, open: 2000, layout: 796 }), all = ['closed', 'half', 'full'];
    assert.equal(restingDetent(410, 0.6, h, all), 'full');      // up from half
    assert.equal(restingDetent(720, -0.6, h, all), 'half');     // down from the top
    assert.equal(restingDetent(720, -3, h, all), 'closed');     // hard down: closed
    assert.equal(restingDetent(120, 0.5, h, all), 'half');      // up from closed
    assert.equal(restingDetent(740, 1, h, all), 'full');        // past the top: stays
    assert.equal(restingDetent(105, -1, h, all), 'closed');
});

test('dragged past the ends the sheet follows less and less', () => {
    assert.equal(rubberBand(400, 130, 732, 796), 400);
    const over = rubberBand(832, 130, 732, 796) - 732;
    assert(over > 0 && over < 60);
    const under = 130 - rubberBand(30, 130, 732, 796);
    assert(under > 0 && under < 60);
});

test('on a phone, an open list of points hides hints but not errors', async () => {
    const { readFile } = await import('node:fs/promises');
    const css = await readFile(new URL('../src/app/global.css', import.meta.url), 'utf8');
    const rules = [...css.matchAll(/^[^\S\n]*(\.app[^{}\n]*:has\(\.route-picker\[data-list\]\) \.status[^{\n]*)\{([^}]*)\}/gm)];
    const hiding = rules.filter(([, , body]) => /opacity: 0/.test(body));
    assert.equal(hiding.length, 1);
    assert.match(hiding[0][1], /\.status:not\(\.warn\)/);
    assert.ok(rules.some(([, selector, body]) => /\.status\.warn/.test(selector) && /--rp-grow/.test(body)));
});
