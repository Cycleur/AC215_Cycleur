import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyStep, buildRequest } from '../src/lib/advisor.mjs';

test('the Advisor request sends saved IDs and client time without browser context', () => {
    const body = buildRequest({ question: 'ok?', turnId: 't1', rideId: 'r1', versionId: 'version-2',
        now: new Date('2026-11-27T20:10:00Z'), tz: 'America/New_York' });
    assert.deepEqual(body, { v: 2, message: 'ok?', turn_id: 't1', ride_id: 'r1', route_version_id: 'version-2',
        client: { now: '2026-11-27T20:10:00.000Z', tz: 'America/New_York' } });
});

test('a step with the same key updates its line in place', () => {
    let steps = applyStep([], { type: 'step', key: 'a', text: 'working', live: true });
    steps = applyStep(steps, { type: 'step', key: 'b', text: 'other', live: true });
    steps = applyStep(steps, { type: 'step', key: 'a', text: 'done' });
    assert.deepEqual(steps.map(s => [s.key, s.text, s.live]), [['a', 'done', false], ['b', 'other', true]]);
});
