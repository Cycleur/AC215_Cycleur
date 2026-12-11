import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MAX_CHAIN, REFINE_LABELS, askedOf, changedStretches, labelsFor, lineage, originLabel, promptOf, recap, refineNote, restoreNote, versionList, wishChain } from '../src/lib/versions.mjs';

const BASE = { shortest: 'Shortest', preferred: 'Best match' };

test('a changed ride names its routes after the change, any other keeps the planner names', () => {
    assert.equal(labelsFor({ refine: { reason: 'changed' } }, BASE), REFINE_LABELS);
    assert.equal(labelsFor({}, BASE), BASE);
    assert.deepEqual(labelsFor({ planned_with: { loop_m: 6000 } }, BASE), { ...BASE, shortest: 'Plain loop' });   // a loop's first option
    assert.equal(labelsFor({ planned_with: { max_detour: 1 } }, BASE), BASE);
    assert.equal(labelsFor(null, BASE), BASE);
});

test('the versions are the route results in the history, then the current one if it has routes', () => {
    const history = [
        { id: 'a-question', route_version_id: 'a', role: 'user', text: 'quiet' },
        { id: 'a-result', route_version_id: 'a', role: 'assistant', text: '…' },
        { id: 'advisor-1-user', route_version_id: 'a', role: 'user', text: 'is it hilly?' },
        { id: 'x-question', route_version_id: 'x', role: 'user', text: 'failed plan' },      // no result: not a version
        { id: 'b-result', route_version_id: 'b', role: 'assistant', text: '…', origin: { kind: 'refine', from: 'a' } },
        { id: 'b-result', route_version_id: 'b', role: 'assistant', text: '…' },               // the same record twice
    ];
    const list = versionList(history, { id: 'c', hasResult: true, origin: { kind: 'plan', from: 'b' } });
    assert.deepEqual(list.map(v => [v.id, v.n, v.name, v.current]), [['a', 1, 'v1', false], ['b', 2, 'v2', false], ['c', 3, 'v3', true]]);
    assert.deepEqual(list[1].origin, { kind: 'refine', from: 'a' });
    assert.equal(versionList(history, { id: 'c', hasResult: false }).length, 2);
    assert.equal(versionList(history, { id: 'b', hasResult: true }).length, 2);     // the current one already listed
});

test('a version used again keeps the number of the one it copies, and the next new one counts on', () => {
    const result = (id, origin) => ({ id: `${id}-result`, route_version_id: id, role: 'assistant', text: '…', ...(origin ? { origin } : {}) });
    const history = [
        result('a', { kind: 'plan' }), result('b', { kind: 'refine', from: 'a' }), result('c', { kind: 'refine', from: 'b' }),
        result('d', { kind: 'restore', from: 'b' }),       // v2 used again: v2′, not v4
        result('e', { kind: 'refine', from: 'd' }),        // changed from v2′: the next number, v4
        result('f', { kind: 'restore', from: 'd' }),       // v2′ used again: still v2′
    ];
    const list = versionList(history, { id: 'g', hasResult: true, origin: { kind: 'restore', from: 'gone' } });
    assert.deepEqual(list.map(v => [v.id, v.name, v.again]), [
        ['a', 'v1', false], ['b', 'v2', false], ['c', 'v3', false], ['d', 'v2′', true], ['e', 'v4', false], ['f', 'v2′', true],
        ['g', 'v5', false],                                // copies a version not in the list: a number of its own
    ]);
    assert.equal(list[3].n, 2);
});

test('each version says where it came from', () => {
    const numberOf = id => ({ a: 'v1', b: 'v2', c: 'v2′' })[id];
    assert.equal(originLabel({ kind: 'refine', from: 'b' }, numberOf), 'changed from v2');
    assert.equal(originLabel({ kind: 'refine', from: 'c' }, numberOf), 'changed from v2′');
    assert.equal(originLabel({ kind: 'restore', from: 'a' }, numberOf), 'used again');
    assert.equal(originLabel({ kind: 'refine', from: 'gone' }, numberOf), 'changed from an earlier version');
    assert.equal(originLabel({ kind: 'points', from: 'a' }, numberOf), 'new points');
    assert.equal(originLabel({ kind: 'plan', from: 'a' }, numberOf), 'described again');
    assert.equal(originLabel({ kind: 'plan' }, numberOf), 'first plan');
    assert.equal(originLabel({ kind: 'copy' }, numberOf), 'copied from another ride');
    assert.equal(originLabel(null, numberOf), '');
});

test('the wish chain grows with each change and is kept by a version used again', () => {
    assert.equal(wishChain({ kind: 'plan' }, 'quiet streets'), 'quiet streets');
    assert.equal(wishChain(null, ''), '(a photo)');
    const changed = { kind: 'refine', chain: 'quiet streets' };
    assert.equal(wishChain(changed, 'more water'), 'quiet streets → more water');
    // used again: its chain is the copied version's, and its own words are the copied version's too
    assert.equal(wishChain({ kind: 'restore', chain: 'quiet streets' }, 'more water'), 'quiet streets → more water');
    const long = wishChain({ kind: 'refine', chain: 'x'.repeat(MAX_CHAIN) }, 'shorter');
    assert.equal(long.length, MAX_CHAIN);
    assert.ok(long.endsWith('→ shorter'));
});

test('a message that changed nothing gets a note saying why', () => {
    assert.match(refineNote({ reason: 'same_wish' }), /already found for/);
    assert.match(refineNote({ reason: 'unsupported', unsupported: ['traffic lights', 'hills'] }), /cannot change traffic lights and hills yet/);
    assert.match(refineNote({ reason: 'nothing_better', limit_m: 12345, length: 'same' }), /12\.3 km.*longer/);
    assert.doesNotMatch(refineNote({ reason: 'nothing_better', limit_m: 12345, length: 'longer' }), /Say/);
    assert.match(refineNote({ reason: 'too_few_scores' }), /Too few places/);
    assert.equal(refineNote({ reason: 'changed' }), '');
});

// A line 1 km east along a street; the changed route leaves it for about 300 m in the middle, ~150 m to the north
const LAT = 42.36;
const east = m => -71.06 + m / (111320 * Math.cos((LAT * Math.PI) / 180));
const north = m => LAT + m / 110540;
const original = [0, 250, 500, 750, 1000].map(m => [east(m), LAT]);

test('the changed stretches are where a route leaves the original, joined to it at both ends', () => {
    const route = [[east(0), LAT], [east(250), LAT], [east(350), LAT], [east(400), north(150)], [east(600), north(150)], [east(650), LAT], [east(1000), LAT]];
    const stretches = changedStretches(route, original);
    assert.equal(stretches.length, 1);
    const [path] = stretches;
    assert.deepEqual(path[0], [LAT, east(350)]);               // starts on the original
    assert.deepEqual(path.at(-1), [LAT, east(650)]);           // and ends on it
    assert.equal(path.length, 4);
    assert.deepEqual(changedStretches(original, original), []);
    assert.deepEqual(changedStretches([], original), []);
});

test('a version comes from the whole line before it; one used again drops the versions after the one it copies', () => {
    const versions = [
        { id: 'a', n: 1, origin: { kind: 'plan' } },
        { id: 'b', n: 2, origin: { kind: 'refine', from: 'a' } },
        { id: 'c', n: 3, origin: { kind: 'plan', from: 'b', chain: 'quiet → trees' } },
        { id: 'd', n: 4, origin: { kind: 'points', from: 'c' } },
        { id: 'e', n: 5, origin: { kind: 'plan', from: 'd' } },                     // described again: still comes from v4
        { id: 'f', n: 6, origin: { kind: 'restore', from: 'c' }, current: true },    // v3 used again: v4 and v5 drop out
        { id: 'g', n: 7, origin: { kind: 'copy' } },
    ];
    assert.deepEqual(lineage(versions, 'e').map(v => v.n), [1, 2, 3, 4]);
    assert.deepEqual(lineage(versions, 'f').map(v => v.n), [1, 2, 3]);
    assert.deepEqual(lineage(versions, 'a'), []);
    assert.deepEqual(lineage(versions, 'g'), []);
    assert.deepEqual(lineage(versions, 'missing'), []);
    // a loop in the origins (should never happen) stops instead of spinning
    assert.deepEqual(lineage([{ id: 'x', n: 1, origin: { kind: 'refine', from: 'y' } }, { id: 'y', n: 2, origin: { kind: 'refine', from: 'x' } }], 'x').map(v => v.n), [2]);
    assert.match(restoreNote(3), /^Back to v3: /);
});

test('a version is shown with the message it was asked with, else with what made it', () => {
    const history = [
        { id: 'a-question', role: 'user', text: ' more trees ' },
        { id: 'b-question', role: 'user', text: '', image: 'data:…' },
    ];
    const nameOf = id => ({ a: 'v1', b: 'v2', c: 'v1′' })[id];
    const versions = [
        { id: 'a', origin: { kind: 'plan' } }, { id: 'b', origin: { kind: 'plan', from: 'a' } },
        { id: 'c', origin: { kind: 'restore', from: 'a' } }, { id: 'e', origin: { kind: 'restore', from: 'c' } },
    ];
    assert.equal(promptOf(history, { id: 'a' }, nameOf), '“more trees”');
    assert.equal(promptOf(history, { id: 'b' }, nameOf), 'A photo');
    // used again (even a copy of a copy): what the version it copies was asked with
    assert.equal(promptOf(history, versions[2], nameOf, versions), '“more trees”');
    assert.deepEqual(askedOf(history, versions[3], versions), { text: 'more trees', photo: false });
    assert.deepEqual(askedOf(history, { id: 'b' }), { text: '', photo: true });
    assert.equal(promptOf(history, { id: 'p', origin: { kind: 'points', from: 'a' } }, nameOf), 'New points');
    assert.equal(promptOf(history, { id: 'd', origin: null }, nameOf), 'No message');
    // a loop in the origins (should never happen) stops
    const x = { id: 'x', origin: { kind: 'restore', from: 'y' } };
    assert.equal(askedOf([], x, [x, { id: 'y', origin: { kind: 'restore', from: 'x' } }]), null);
});

test('the recap sums up where the ride goes, every wish with its reason, and how long it may be', () => {
    const loop = { origin: { name: 'Harvard Square' }, via: [{ name: 'Fresh Pond' }, null], destination: { name: 'ignored' }, loop: { km: null } };
    const changed = {
        weights: [{ dimension: 'traffic', reason: 'quiet streets', weight: -0.5 }, { dimension: 'tree_canopy', reason: 'shade', weight: 0.9 }, { dimension: 'water', reason: '', weight: 0 }],
        must_have: ['tree_canopy', 'water'], refine: { length: 'longer', limit_m: 12300 },
    };
    assert.equal(recap(loop, changed), 'Keeping in mind everything you asked for: from Harvard Square, past Fresh Pond and back to the start; '
        + 'more tree canopy (shade; a must), less traffic (quiet streets), water (a must); longer than before, up to 12.3 km.');
    assert.equal(recap({ origin: { here: true }, via: [], destination: { lat: 1, lng: 2 }, loop: null }, { weights: [], max_detour: 0.3 }),
        'Keeping in mind everything you asked for: from your location to the destination; at most 30% longer than the shortest way.');
    assert.equal(recap({ origin: { name: 'Home' }, via: [], destination: null, loop: { km: 15 } }, { weights: [], max_detour: 0.3 }),
        'Keeping in mind everything you asked for: from Home on a loop of about 15 km.');
    assert.equal(recap({ origin: { name: 'Home' }, via: [], destination: { name: 'Work' }, loop: null }, { weights: [], refine: { length: 'same', limit_m: 5000 } }),
        'Keeping in mind everything you asked for: from Home to Work; up to 5.0 km long.');
    assert.equal(recap(null, null), '');
    assert.equal(recap(null, { weights: [] }), '');
});
