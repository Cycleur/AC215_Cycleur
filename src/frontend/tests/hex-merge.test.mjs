import test from 'node:test';
import assert from 'node:assert/strict';
import { MAX_DRAWN, groupLook, mergeLevel } from '../src/lib/hex-merge.mjs';

test('the phone draws the cells themselves up to MAX_DRAWN in view, then parents of 7, 49, 343', () => {
    assert.equal(MAX_DRAWN, 30000);
    assert.equal(mergeLevel(0), 0);
    assert.equal(mergeLevel(30000), 0);
    assert.equal(mergeLevel(41150), 1);            // the 50-60 km round trip seen whole: about 5,900 parents
    assert.equal(mergeLevel(210000), 1);
    assert.equal(mergeLevel(210001), 2);
    assert.equal(mergeLevel(3000000), 3);          // the largest ride in the logs: about 8,700 parents
    assert.equal(mergeLevel(1e9), 3);              // never more than three steps
});

test('a parent takes the mean score of its cells, glass until one answers, fainter when few of its cells are there', () => {
    const colorFor = v => (v === null ? 'grey' : `c${v.toFixed(2)}`);
    assert.deepEqual(groupLook({ count: 7, arrived: 0, n: 0, sum: 0 }, 1, colorFor), { color: null, cover: 1 });
    assert.deepEqual(groupLook({ count: 7, arrived: 3, n: 2, sum: 1.5 }, 1, colorFor), { color: 'c0.75', cover: 1 });
    assert.equal(groupLook({ count: 2, arrived: 2, n: 0, sum: 0 }, 1, colorFor).color, 'grey');
    assert.ok(Math.abs(groupLook({ count: 1, arrived: 1, n: 1, sum: 0.2 }, 1, colorFor).cover - (0.45 + 1 / 7)) < 1e-9);
    assert.ok(groupLook({ count: 10, arrived: 1, n: 1, sum: 0.2 }, 2, colorFor).cover < 0.7);
});
