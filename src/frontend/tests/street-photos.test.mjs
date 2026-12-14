import test from 'node:test';
import assert from 'node:assert/strict';
import { SHOTS_MAX, pickShots, askPlacesOf, routeId, yearOf, mergeSequence, edgeToLoad, dayOf } from '../src/lib/street-photos.mjs';

const spot = (n, match = 0.9) => ({ lat: 42 + n / 100, lon: -71 - n / 100, match, along_m: n * 300 });
const photo = id => ({ id, thumb: `t-${id}`, large: `l-${id}`, captured_at: Date.UTC(2021, 5, 1), distance_m: 5, link: `m-${id}` });

test('the best places that have a photo are shown, in the order of the fit', () => {
    const spots = [spot(0), spot(1), spot(2), spot(3), spot(4)];
    const photos = [null, photo('b'), null, photo('d'), photo('e')];
    const shots = pickShots(spots, photos);
    assert.deepEqual(shots.map(s => s.photo.id), ['b', 'd', 'e']);
    assert.deepEqual(shots[0], { lat: 42.01, lng: -71.01, match: 0.9, along_m: 300, facing: null, photo: photo('b') });
    assert.equal(pickShots([{ ...spot(0), facing: 95 }], [photo('a')])[0].facing, 95);     // a panorama opens turned there
});

test('at most three, fewer when the photos run out, none without spots or photos', () => {
    const spots = [spot(0), spot(1), spot(2), spot(3)];
    const all = [photo('a'), photo('b'), photo('c'), photo('d')];
    assert.equal(SHOTS_MAX, 3);
    assert.equal(pickShots(spots, all).length, 3);
    assert.equal(pickShots(spots, all, 2).length, 2);
    assert.equal(pickShots(spots, [null, photo('b'), null, null]).length, 1);
    assert.deepEqual(pickShots([], []), []);
    assert.deepEqual(pickShots(undefined, undefined), []);
    assert.deepEqual(pickShots(spots, null), []);
});

test('the request carries lat and lon of each spot, and its facing when it has one', () => {
    assert.deepEqual(askPlacesOf([spot(1)]), [{ lat: 42.01, lon: -71.01 }]);
    assert.deepEqual(askPlacesOf([{ ...spot(1), facing: 0 }, { ...spot(2), facing: null }]),
        [{ lat: 42.01, lon: -71.01, facing: 0 }, { lat: 42.02, lon: -71.02 }]);
    assert.deepEqual(askPlacesOf(undefined), []);
});

test('a route is told from another by region, kind, length and shape', () => {
    const route = { kind: 'balanced', distance_m: 5120.5, geometry: { coordinates: [[0, 0], [1, 1], [2, 2]] } };
    assert.equal(routeId('city', route), 'city:balanced:5120.5:3');
    assert.notEqual(routeId('city', route), routeId('city', { ...route, distance_m: 5200 }));
    assert.notEqual(routeId('city', route), routeId('other', route));
});

test('the year of a photo, empty without a date', () => {
    assert.equal(yearOf(photo('a')), '2021');
    assert.equal(yearOf({ captured_at: null }), '');
    assert.equal(yearOf(null), '');
});

const step = at => ({ id: `p${at}`, at });
const windowOf = (total, from, to) => ({ total, start: from, images: Array.from({ length: to - from + 1 }, (_, i) => step(from + i)) });

test('windows of a sequence are kept in order, without repeats', () => {
    const first = mergeSequence(null, windowOf(100, 40, 60));
    assert.equal(first.total, 100);
    assert.equal(first.images.length, 21);
    const both = mergeSequence(first, windowOf(100, 55, 75));
    assert.deepEqual(both.images.map(i => i.at), Array.from({ length: 36 }, (_, i) => 40 + i));
    const before = mergeSequence(both, { total: 100, images: [step(30), step(39)] });      // a gap where a photo was left out
    assert.deepEqual(before.images.slice(0, 3).map(i => i.at), [30, 39, 40]);
});

test('a new window is asked for near an end of what is known, unless the sequence ends there', () => {
    const seq = mergeSequence(null, windowOf(100, 40, 60));     // positions 0..20
    assert.equal(edgeToLoad(seq, 10), null);
    assert.equal(edgeToLoad(seq, 17), 'p60');
    assert.equal(edgeToLoad(seq, 3), 'p40');
    const start = mergeSequence(null, windowOf(30, 0, 10));
    assert.equal(edgeToLoad(start, 0), null);                    // the first photo of the sequence
    const end = mergeSequence(null, windowOf(11, 0, 10));
    assert.equal(edgeToLoad(end, 10), null);                     // and the last
    assert.equal(edgeToLoad(null, 0), null);
});

test('a photo date reads like Mar 21, 2024', () => {
    assert.equal(dayOf({ captured_at: Date.UTC(2024, 2, 21, 15) }), 'Mar 21, 2024');
    assert.equal(dayOf({}), '');
});
