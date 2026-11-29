import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyStep, buildHistory, buildRequest, buildRoute, sampleLine } from '../src/lib/advisor.mjs';

const line = [[-71.0589, 42.3601], [-71.0702, 42.3571], [-71.0987, 42.3540]];
const route = (kind, extra = {}) => ({
    kind, geometry: { type: 'LineString', coordinates: line }, distance_m: 3400, detour: 0.1, match: 0.8, alternative: false,
    profile: { tree_canopy: 0.7, water_access: 0.4, scenic_appeal: 0.6, grassland: 0.3, urban_density: 0.2, road_width: 0.1 }, ...extra,
});
const result = {
    region_id: 'city_ma_boston_big', recommended: 'preferred', intensity: 0.7, must_have: [],
    weights: [{ dimension: 'tree_canopy', weight: 0.9, reason: 'trees' }],
    routes: [route('shortest', { distance_m: 3100, detour: 0 }), route('preferred')],
};
const points = { origin: { lat: 42.3601, lng: -71.0589 }, destination: { lat: 42.354, lng: -71.0987 } };

test('sampling keeps both ends, spaces the points evenly and never exceeds 100', () => {
    const sampled = sampleLine(line);
    assert.deepEqual([sampled[0], sampled.at(-1)], [line[0], line.at(-1)]);
    assert.ok(sampled.length > 10 && sampled.length <= 100);
    assert.equal(sampleLine([[-71, 42], [-70, 42]]).length, 100);
    assert.equal(sampleLine([[-71, 42], [-71, 42]]).length, 2);
});

test('history drops errors, cuts long texts, keeps 12 and does not repeat a retried question', () => {
    const items = [...Array.from({ length: 20 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', text: `m${i}` })),
        { role: 'assistant', text: 'boom', error: true }, { role: 'user', text: 'x'.repeat(5000) }, { role: 'user', text: 'again?' }];
    const history = buildHistory(items, 'again?');
    assert.equal(history.length, 12);
    assert.equal(history.at(-1).text.length, 4000);
    assert.ok(history.every(t => t.text !== 'boom' && t.text !== 'again?'));
});

test('ride advice stays in the history for follow-up questions', () => {
    const history = buildHistory([{ role: 'assistant', text: 'Fine.', recommendations: [{ topic: 'weather', text: 'Wear gloves.' }] }], 'why?');
    assert.equal(history[0].text, 'Fine.\n- weather: Wear gloves.');
});

test('the request has only the fields of the contract', () => {
    const body = buildRequest({ question: 'ok?', turnId: 't1', rideId: 'r1', history: [], now: new Date('2026-11-27T20:10:00Z'),
        tz: 'America/New_York', route: buildRoute({ result, kind: 'preferred', locked: true, points, asked: 'trees' }) });
    assert.deepEqual(Object.keys(body).sort(), ['client', 'history', 'message', 'ride_id', 'route', 'turn_id', 'v']);
    assert.equal(body.route.state, 'locked');
    assert.equal(body.route.shortest_m, 3100);
    assert.deepEqual(body.route.origin, { lat: 42.3601, lon: -71.0589 });
    assert.deepEqual(body.route.wish.weights, [{ dimension: 'tree_canopy', weight: 0.9 }]);
    assert.ok(body.route.routes.every(r => !('geometry' in r) && Object.keys(r.profile).length === 5));
});

test('a step with the same key updates its line in place', () => {
    let steps = applyStep([], { type: 'step', key: 'a', text: 'working', live: true });
    steps = applyStep(steps, { type: 'step', key: 'b', text: 'other', live: true });
    steps = applyStep(steps, { type: 'step', key: 'a', text: 'done' });
    assert.deepEqual(steps.map(s => [s.key, s.text, s.live]), [['a', 'done', false], ['b', 'other', true]]);
});
