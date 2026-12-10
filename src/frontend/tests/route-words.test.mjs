import { test } from 'node:test';
import assert from 'node:assert/strict';
import { rideTime, routeDetails, whyRoute } from '../src/lib/route-words.mjs';

const shortest = { kind: 'shortest', distance_m: 4000, profile: { tree_canopy: 0.2, water_access: 0.1, urban_density: 0.6 } };
const greener = { kind: 'preferred', distance_m: 4800, profile: { tree_canopy: 0.5, water_access: 0.3, urban_density: 0.6 } };
const weights = [{ dimension: 'tree_canopy', weight: 0.8 }, { dimension: 'water_access', weight: 0.4 }, { dimension: 'urban_density', weight: -0.3 }];

test('ride time: 15 km/h, to the nearest 5 minutes, 5 at least, hours past 60', () => {
    assert.equal(rideTime(400), '5 min');
    assert.equal(rideTime(4000), '15 min');
    assert.equal(rideTime(6300), '25 min');
    assert.equal(rideTime(20000), '1 h 20 min');
    assert.equal(rideTime(15500), '1 h 00 min');
});

test('why: the two qualities that make the route fit best, in words, and the extra length', () => {
    assert.equal(whyRoute(greener, shortest, weights), 'More tree shade and more time by the water, for 0.8 km more riding.');
    assert.equal(whyRoute(shortest, shortest, weights), 'The most direct way.');
    assert.equal(whyRoute(shortest, shortest, weights, { refine: true }), 'Your route as it was.');
    // nothing better (or no wish): different streets
    assert.equal(whyRoute({ ...greener, profile: shortest.profile }, shortest, weights), 'Different streets, 0.8 km more riding.');
    assert.equal(whyRoute({ ...greener, distance_m: 4020 }, shortest, []), 'Different streets, about as long.');
    // a quality the rider wants less of counts when the route has less of it
    const calmer = { kind: 'balanced', distance_m: 4300, profile: { ...shortest.profile, urban_density: 0.3 } };
    assert.equal(whyRoute(calmer, shortest, weights), 'Fewer dense blocks, for 0.3 km more riding.');
    for (const r of [greener, calmer]) assert.doesNotMatch(whyRoute(r, shortest, weights), /%|\d\.\d\d/);
});

test('details: length and time against the shortest, and the qualities asked for in words', () => {
    assert.deepEqual(routeDetails(greener, shortest, weights), [
        '0.8 km longer than the shortest, about 3 min more.',
        'Compared with the shortest: more tree shade, more time by the water and about the same urban density.',
    ]);
    assert.deepEqual(routeDetails(shortest, shortest, weights), ['The least riding between your points.']);
    assert.deepEqual(routeDetails(greener, shortest, weights, { refine: true })[0], '0.8 km longer than your route, about 3 min more.');
});
