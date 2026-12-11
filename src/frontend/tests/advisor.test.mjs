import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyStep, buildRequest, plainText } from '../src/lib/advisor.mjs';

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

test('copying an answer keeps the figures behind its hover notes', () => {
    const answer = 'A light breeze [in the early afternoon](# "14:00–14:37"), and [about half of it is lit](# \'50% lit\').';
    assert.equal(plainText(answer), 'A light breeze in the early afternoon (14:00–14:37), and about half of it is lit (50% lit).');
    assert.equal(plainText('Mostly on [bike paths](#).'), 'Mostly on bike paths.');
    assert.equal(plainText('With [no climbs](# "no climbs").'), 'With no climbs.');
    assert.equal(plainText('See [the guide](https://example.org "Guide").'), 'See [the guide](https://example.org "Guide").');
    assert.equal(plainText(undefined), '');
});
