import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cutRoute, TRAFFIC_COLORS, TRAFFIC_LABELS } from '../src/lib/traffic.mjs';

// Due east along the equator: shares of the length are shares of the longitude
const line = [[0, 0], [0.25, 0], [1, 0]];

test('the route is cut where the status changes, keeping its own bends', () => {
    const parts = cutRoute(line, [[0, 0.5, 'ok'], [0.5, 0.75, 'slow'], [0.75, 1, 'unknown']]);
    assert.deepEqual(parts.map(p => p.status), ['ok', 'slow', 'unknown']);
    assert.deepEqual(parts[0].path, [[0, 0], [0, 0.25], [0, 0.5]]);
    assert.deepEqual(parts[1].path, [[0, 0.5], [0, 0.75]]);
    assert.deepEqual(parts[2].path.at(-1), [0, 1]);
});

test('bad input draws nothing', () => {
    assert.deepEqual(cutRoute([[0, 0]], [[0, 1, 'ok']]), []);
    assert.deepEqual(cutRoute(line, null), []);
    assert.deepEqual(cutRoute(line, [[0.5, 0.5, 'ok'], [0, 1, 'purple']]), []);
});

test('every status has a colour and a name', () => {
    assert.deepEqual(Object.keys(TRAFFIC_COLORS), Object.keys(TRAFFIC_LABELS));
});
