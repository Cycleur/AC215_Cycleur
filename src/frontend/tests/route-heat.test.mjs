import test from 'node:test';
import assert from 'node:assert/strict';
import { latLngToCell } from 'h3-js';
import { heatStretches, meanAlong, pathLength } from '../src/lib/route-heat.mjs';

// A straight line east along 42.36 N, a point every ~40 m
const line = n => Array.from({ length: n }, (_, i) => [-71.1 + i * 0.0005, 42.36]);
const cellOf = ([lon, lat]) => latLngToCell(lat, lon, 9);

test('no scores, no stretches', () => {
    assert.deepEqual(heatStretches(line(10), {}), []);
    assert.deepEqual(heatStretches(line(1), { [cellOf(line(1)[0])]: 0.5 }), []);
    assert.deepEqual(heatStretches(line(10), null), []);
});

test('one score along the whole line is one stretch through every point', () => {
    const coords = line(12);
    const values = Object.fromEntries(coords.map(c => [cellOf(c), 0.5]));
    const stretches = heatStretches(coords, values);
    assert.equal(stretches.length, 1);
    assert.equal(stretches[0].value, 0.5);
    assert.equal(stretches[0].path.length, coords.length);
    assert.deepEqual(stretches[0].path[0], [42.36, -71.1]);
});

test('poor then good: the colour changes along the line, stretches meet end to end, values stay in 0..1', () => {
    const coords = line(80);                                          // about 3.3 km
    const values = Object.fromEntries(coords.map((c, i) => [cellOf(c), i < 40 ? 0 : 1]));
    const stretches = heatStretches(coords, values);
    assert.ok(stretches.length >= 2);
    assert.equal(stretches[0].value, 0);
    assert.equal(stretches[stretches.length - 1].value, 1);
    for (let i = 1; i < stretches.length; i++) {
        assert.deepEqual(stretches[i].path[0], stretches[i - 1].path[stretches[i - 1].path.length - 1]);
    }
    for (const s of stretches) assert.ok(s.value >= 0 && s.value <= 1);
    const points = stretches.reduce((n, s) => n + s.path.length - 1, 1);
    assert.equal(points, coords.length);
});

test('places with no score are grey (null) where no scored place is near', () => {
    const coords = line(80);
    const values = Object.fromEntries(coords.slice(0, 20).map(c => [cellOf(c), 0.8]));
    const stretches = heatStretches(coords, values, { relative: false });
    assert.equal(stretches[stretches.length - 1].value, null);
    assert.ok(Math.abs(stretches[0].value - 0.8) <= 1 / 28);      // rounded to one of the colour steps
    assert.equal(heatStretches(coords, values)[0].value, 0.5);      // against itself, a route of one score is the middle
});

test('against itself, a middling route still shows its weakest and best stretches at the two ends of the scale', () => {
    const coords = line(80);
    const values = Object.fromEntries(coords.map((c, i) => [cellOf(c), 0.4 + 0.2 * (i / 79)]));     // 0.4 rising to 0.6
    const own = heatStretches(coords, values);
    assert.equal(own[0].value, 0);
    assert.equal(own[own.length - 1].value, 1);
    const plain = heatStretches(coords, values, { relative: false });
    assert.ok(plain[0].value >= 0.35 && plain[plain.length - 1].value <= 0.65);
});

test('against itself, a route that hardly varies stays near the middle instead of being blown up', () => {
    const coords = line(80);
    const values = Object.fromEntries(coords.map((c, i) => [cellOf(c), i < 40 ? 0.6 : 0.63]));
    for (const s of heatStretches(coords, values)) assert.ok(s.value >= 0.3 && s.value <= 0.7, String(s.value));
});

test('against itself, a short extreme stretch does not set the ends', () => {
    const coords = line(200);                                      // about 8 km, 0.3 rising to 0.7
    const values = Object.fromEntries(coords.map((c, i) => [cellOf(c), 0.3 + 0.4 * (i / 199)]));
    values[cellOf(coords[100])] = 0;                               // one cell in the middle scores nothing (a few hundred metres)
    const own = heatStretches(coords, values);
    assert.equal(own[0].value, 0);                                 // the weak start is still the weakest end, not pushed up by the dip
    assert.equal(own[own.length - 1].value, 1);
});

test('a path is as long as its legs, in metres', () => {
    assert.equal(pathLength([]), 0);
    assert.equal(pathLength([[42.36, -71.1]]), 0);
    const east = pathLength([[42.36, -71.1], [42.36, -71.09]]);              // 0.01° of longitude at 42.36 N: about 823 m
    assert.ok(Math.abs(east - 823) < 5, `${east}`);
    const north = pathLength([[42.36, -71.1], [42.37, -71.1], [42.38, -71.1]]);
    assert.ok(Math.abs(north - 2 * 1112) < 25, `${north}`);
});

test('the mean score along paths is weighted by length, and leaves out places with no score', () => {
    const latlng = line(21).map(([lon, lat]) => [lat, lon]);
    const half = 10;
    const values = Object.fromEntries(line(21).map((c, i) => [cellOf(c), i < half ? 0.2 : 0.8]));
    const mean = meanAlong([latlng], values);
    assert.ok(mean > 0.2 && mean < 0.8, `${mean}`);
    assert.equal(meanAlong([latlng.slice(0, 3)], Object.fromEntries(line(3).map(c => [cellOf(c), 0.4]))).toFixed(6), '0.400000');
    assert.equal(meanAlong([latlng], {}), null);
    assert.equal(meanAlong([], values), null);
    assert.equal(meanAlong([latlng.slice(0, 5)], Object.fromEntries(line(5).map(c => [cellOf(c), null]))), null);
});
