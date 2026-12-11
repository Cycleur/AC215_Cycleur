import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { latestBatch, sheetHeight, visibleSheetHeight } from '../src/lib/mobile-layout.mjs';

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

test('sheet accepts arbitrary heights and keeps input space in short viewports', () => {
    assert.equal(sheetHeight(0.413, 800), 330.4);
    assert.equal(sheetHeight(5, 800), 752);
    assert.equal(sheetHeight(-1, 800), 220);
    assert.equal(sheetHeight(-1, 300), 220);
    assert.equal(sheetHeight(0.5, 800), 400); // fraction survives keyboard viewport changes
    assert.equal(sheetHeight(0.5, 400), 220);
});

test('keyboard raises the sheet without scaling away the manually chosen height', () => {
    assert.equal(visibleSheetHeight(0.413, 800, 800), 330.4);
    assert.equal(visibleSheetHeight(0.413, 800, 500), 330.4);
    assert.equal(visibleSheetHeight(0.413, 800, 300), 282);
    assert.equal(visibleSheetHeight(0.413, 800, 800), 330.4);
    assert(Math.abs(visibleSheetHeight(0.5, 844, 320) - 300.8) < 0.001);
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

test('at its highest the sheet leaves the menu button clear', () => {
    assert.equal(sheetHeight(5, 844, 64), 780);
    assert.equal(sheetHeight(5, 844, 0), 844 * 0.94);
    assert.equal(sheetHeight(0.3, 844, 64), 253.2);
    assert.equal(visibleSheetHeight(5, 844, 500, 64), 436);
});

test('a flick carries the sheet on to the next resting height in its direction', async () => {
    const { nextSnap, SHEET_LOW, SHEET_MID, SHEET_MAX } = await import('../src/lib/mobile-layout.mjs');
    assert.equal(nextSnap(0.3, 1, 844, 64), SHEET_MID);
    assert.equal(nextSnap(0.3, -1, 844, 64), SHEET_LOW);
    assert.equal(nextSnap(0.6, 1, 844, 64), SHEET_MAX);
    assert.equal(nextSnap(0.6, -1, 844, 64), SHEET_MID);
    assert.equal(nextSnap(SHEET_MAX, 1, 844, 64), SHEET_MAX);
    assert.equal(nextSnap(SHEET_LOW, -1, 844, 64), SHEET_LOW);
    assert.equal(nextSnap(SHEET_MID, 1, 844, 64), SHEET_MAX);
});
