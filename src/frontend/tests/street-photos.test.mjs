import test from 'node:test';
import assert from 'node:assert/strict';
import { SHOTS_MAX, pickShots, askPlacesOf, routeId, yearOf } from '../src/lib/street-photos.mjs';

const spot = (n, match = 0.9) => ({ lat: 42 + n / 100, lon: -71 - n / 100, match, along_m: n * 300 });
const photo = id => ({ id, thumb: `t-${id}`, large: `l-${id}`, captured_at: Date.UTC(2021, 5, 1), distance_m: 5, link: `m-${id}` });

test('the best places that have a photo are shown, in the order of the fit', () => {
    const spots = [spot(0), spot(1), spot(2), spot(3), spot(4)];
    const photos = [null, photo('b'), null, photo('d'), photo('e')];
    const shots = pickShots(spots, photos);
    assert.deepEqual(shots.map(s => s.photo.id), ['b', 'd', 'e']);
    assert.deepEqual(shots[0], { lat: 42.01, lng: -71.01, match: 0.9, along_m: 300, photo: photo('b') });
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

test('the request carries lat and lon of each spot, nothing else', () => {
    assert.deepEqual(askPlacesOf([spot(1)]), [{ lat: 42.01, lon: -71.01 }]);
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
