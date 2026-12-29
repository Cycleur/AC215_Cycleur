import assert from 'node:assert/strict';
import { test } from 'node:test';
import { US_STATES, areaOf, areasOf, holds, rings, searchArea, statesToCome } from '../src/lib/areas.mjs';

// An L-shaped "state" (lon, lat): its box also covers the empty corner in the north-east
const STATE = {
    region_id: 'state_x', bbox: [-73, 41, -70, 43],
    outline: { type: 'MultiPolygon', coordinates: [[[[-73, 41], [-70, 41], [-70, 42], [-72, 42], [-72, 43], [-73, 43], [-73, 41]]]] },
};
const CITY = { region_id: 'city_x', bbox: [-72.9, 41.1, -72.5, 41.5], outline: null };            // inside the state
const NEIGHBOUR = { region_id: 'city_y', bbox: [-71.2, 42.2, -70.8, 42.8], outline: null };       // in the corner the state's box covers

test('an outline is drawn as its polygons, a region without one as its box', () => {
    assert.deepEqual(rings(STATE)[0].slice(0, 3), [[41, -73], [41, -70], [42, -70]]);
    assert.deepEqual(rings(CITY), [[[41.1, -72.9], [41.1, -72.5], [41.5, -72.5], [41.5, -72.9]]]);
});

test('a point is covered inside the outline, not in the rest of its box', () => {
    const [state] = areasOf([STATE]);
    assert.equal(holds(state, { lat: 41.5, lng: -71 }), true);
    assert.equal(holds(state, { lat: 42.5, lng: -72.5 }), true);
    assert.equal(holds(state, { lat: 42.5, lng: -71 }), false);                                  // the empty corner
    assert.equal(holds(state, { lat: 40.5, lng: -71 }), false);
});

test('a region inside a larger outline is left out; one in the empty corner of its box stays', () => {
    const areas = areasOf([CITY, NEIGHBOUR, STATE]);
    assert.deepEqual(areas.map(a => a.region_id), ['state_x', 'city_y']);
    assert.equal(areaOf(areas, { lat: 41.2, lng: -72.8 }, { lat: 41.4, lng: -72.6 }).region_id, 'state_x');
    assert.equal(areaOf(areas, { lat: 42.5, lng: -71 }).region_id, 'city_y');
    assert.equal(areaOf(areas, { lat: 41.5, lng: -71 }, { lat: 42.5, lng: -71 }), undefined);     // not both in one area
});

test('a typed place is searched in the area of the point the rider looks at, near it; elsewhere in every area', () => {
    const areas = areasOf([CITY, NEIGHBOUR, STATE]);
    assert.deepEqual(searchArea(areas, { lat: 41.5, lng: -71, name: 'x' }), { regionIds: ['state_x'], near: { lat: 41.5, lng: -71 } });
    assert.deepEqual(searchArea(areas, { lat: 39, lng: -100 }), { regionIds: ['state_x', 'city_y'], near: null });
    assert.deepEqual(searchArea(areas, null), { regionIds: ['state_x', 'city_y'], near: null });
});

test('the states still to come are every state no area covers, by its id or its name', () => {
    assert.equal(US_STATES.length, 51);
    const toCome = statesToCome([{ region_id: 'state_ma', name: 'Massachusetts' }, { region_id: 'west', name: 'Washington' }]);
    assert.equal(toCome.length, 49);
    assert.ok(!toCome.some(([code]) => code === 'ma' || code === 'wa'));
    assert.deepEqual(toCome[0], ['al', 'Alabama']);
    assert.equal(statesToCome([]).length, 51);
});

test('one area of the whole country holds a ride from state to state, and leaves two states to come', () => {
    const country = { region_id: 'us', name: 'United States', bbox: [-125, 24, -66, 50], outline: null };
    const areas = areasOf([STATE, NEIGHBOUR, country]);
    assert.deepEqual(areas.map(a => a.region_id), ['us']);                                          // the states inside it are not drawn
    const [providence, danielson] = [{ lat: 41.82, lng: -71.41 }, { lat: 41.8, lng: -71.89 }];
    assert.equal(areaOf(areas, providence, danielson).region_id, 'us');
    assert.deepEqual(searchArea(areas, providence), { regionIds: ['us'], near: providence });
    assert.deepEqual(statesToCome(areas), [['ak', 'Alaska'], ['hi', 'Hawaii']]);
});
