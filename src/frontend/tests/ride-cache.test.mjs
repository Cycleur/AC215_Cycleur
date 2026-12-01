import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRideCache } from '../src/lib/ride-cache.mjs';
import { createRideWriter } from '../src/lib/ride-persistence.mjs';

const row = (id, revision = 1, at = 100) => ({ id, revision, at });
// A fetch that answers only when told to, counting the reads
function server() {
    const waiting = [];
    const fetchRide = id => new Promise(resolve => waiting.push({ id, resolve }));
    return { fetchRide, waiting, answer: (i, ride) => waiting[i].resolve(ride) };
}

test('a ride read once opens from the cache while the list still shows its revision and time', async () => {
    const s = server();
    const cache = createRideCache(s.fetchRide);
    const loading = cache.load('a');
    s.answer(0, { id: 'a', revision: 1, at: 100, plan: {} });
    await loading;
    assert.equal(cache.get(row('a')).id, 'a');
    assert.equal(cache.get(row('a', 2)), null, 'saved elsewhere: new revision');
    assert.equal(cache.get(row('a', 1, 200)), null, 'conversation added elsewhere: new time');
});

test('reads of the same ride are shared, and a change made meanwhile is never cached', async () => {
    const s = server();
    const cache = createRideCache(s.fetchRide);
    const prefetch = cache.load('a');
    assert.equal(cache.load('a'), prefetch);
    assert.equal(s.waiting.length, 1);
    cache.invalidate('a');                      // saved from this page while the read was under way
    const click = cache.load('a');
    assert.notEqual(click, prefetch);
    s.answer(0, { id: 'a', revision: 1, at: 100 });
    await prefetch;
    assert.equal(cache.get(row('a')), null, 'the older read is not kept');
    s.answer(1, { id: 'a', revision: 2, at: 100 });
    await click;
    assert.equal(cache.get(row('a', 2)).revision, 2);
});

test('nothing is kept while an advisor turn may still write the ride', async () => {
    let clock = 0;
    const s = server();
    const cache = createRideCache(s.fetchRide, { now: () => clock });
    cache.hold('a', 1000);
    const during = cache.load('a');
    s.answer(0, { id: 'a', revision: 1, at: 100 });
    await during;
    assert.equal(cache.get(row('a')), null);
    clock = 1001;                                // the page stopped waiting, and the turn has surely ended
    const after = cache.load('a');
    s.answer(1, { id: 'a', revision: 1, at: 150 });
    await after;
    assert.equal(cache.get(row('a', 1, 150)).at, 150);
    cache.hold('a', 1000);
    assert.equal(cache.get(row('a', 1, 150)), null, 'a new turn drops the kept copy');
    cache.release('a');
    const answered = cache.load('a');
    s.answer(2, { id: 'a', revision: 1, at: 160 });
    await answered;
    assert.equal(cache.get(row('a', 1, 160)).at, 160, 'kept again once the API has answered');
});

test('only the most recently used rides are kept, and clearing drops reads under way', async () => {
    const s = server();
    const cache = createRideCache(s.fetchRide, { size: 2 });
    for (const [i, id] of ['a', 'b', 'c'].entries()) {
        const loading = cache.load(id);
        s.answer(i, { id, revision: 1, at: 100 });
        await loading;
        if (id === 'b') cache.get(row('a'));     // a used again: b is now the oldest
    }
    assert.ok(cache.get(row('a')) && cache.get(row('c')));
    assert.equal(cache.get(row('b')), null);
    const loading = cache.load('d');
    cache.clear();
    s.answer(3, { id: 'd', revision: 1, at: 100 });
    await loading;
    assert.equal(cache.get(row('a')), null);
    assert.equal(cache.get(row('d')), null);
});

test('a failed read is not cached and can be tried again', async () => {
    let fail = true;
    const cache = createRideCache(async id => { if (fail) throw new Error('offline'); return { id, revision: 1, at: 100 }; });
    await assert.rejects(cache.load('a'));
    fail = false;
    await cache.load('a');
    assert.ok(cache.get(row('a')));
});

test('the writer tells which ride still has a save waiting', async () => {
    const writer = createRideWriter({ save: async (_, body) => ({ revision: body.base_revision + 1 }), delay: 100000 });
    try {
        writer.submit({ id: 'a', version_id: 'v1', text: 'Ride', at: 1, points: null, plan: null, result: null });
        assert.equal(writer.pending('a'), true);
        assert.equal(writer.pending('b'), false);
        await writer.flush();
        assert.equal(writer.pending('a'), false);
    } finally { writer.cancel(); }
});
