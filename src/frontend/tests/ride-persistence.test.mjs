import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { createRideWriter, describeRide } from '../src/lib/ride-persistence.mjs';
const fixture = JSON.parse(readFileSync(new URL('./fixtures/ride.json', import.meta.url), 'utf8').replace(/^\uFEFF/, ''));
const copy = value => JSON.parse(JSON.stringify(value));
const setup = save => createRideWriter({ save, delay: 100000, retryDelay: 100000 });

test('the existing ride shape preserves nested facts, completed steps and version associations', () => {
    const description = describeRide(fixture);
    assert.deepEqual(description.version.data.result.routes[0].geometry, fixture.result.routes[0].geometry);
    const answer = description.messages.find(m => m.id === 'answer-1');
    assert.deepEqual(answer.data.recommendations[0].facts, [['Sunset','18:30'],['Duration','20 min']]);
    assert.equal(answer.data.steps[0].live, false);
    assert.equal(answer.data.seconds, 3);
    assert.equal(answer.version_id, fixture.version_id);
});

test('metadata-only changes do not resend versions or conversations', async () => {
    const calls = [];
    const writer = setup(async (_, body) => { calls.push(copy(body)); return {revision:body.base_revision + 1}; });
    try {
        writer.submit(fixture); await writer.flush();
        writer.submit({...fixture, locked:false}); await writer.flush();
        assert.equal(calls.length, 2);
        assert.equal(calls[1].version, undefined);
        assert.deepEqual(calls[1].messages, []);
        assert.equal(calls[1].metadata.locked, false);
        assert.equal(calls[1].base_revision, 1);
    } finally { writer.cancel(); }
});

test('a failed write retries the exact mutation ID and revision', async () => {
    const calls = [];
    let fail = true;
    const writer = setup(async (_, body) => {
        calls.push(copy(body));
        if (fail) { fail = false; throw Object.assign(new Error('temporary'),{status:503}); }
        return {revision:1};
    });
    try {
        writer.submit(fixture);
        await assert.rejects(writer.flush());
        await writer.flush();
        assert.deepEqual(calls[0], calls[1]);
        assert.equal(writer.hasPending(), false);
    } finally { writer.cancel(); }
});

test('queued replans retain every version and associate archived messages correctly', async () => {
    const calls = [];
    const writer = setup(async (_, body) => { calls.push(body); return {revision:body.base_revision + 1}; });
    try {
        writer.submit(fixture);
        const second = {...copy(fixture), version_id:'version-2', asked:'Another preference',
            history:fixture.messages, messages:[], at:fixture.at+1};
        writer.submit(second);
        await writer.flush();
        assert.deepEqual(calls.filter(c=>c.version).map(c=>c.version.id), ['version-1','version-2']);
        assert.ok(calls[1].messages.some(m=>m.id==='answer-1' && m.version_id==='version-1' && m.lane==='history'));
    } finally { writer.cancel(); }
});

test('adopting server history is read-only; cancellation drops pending old-user writes', async () => {
    let calls = 0;
    const writer = setup(async () => { calls++; return {revision:4}; });
    writer.adopt({...fixture, revision:3});
    writer.submit(fixture);
    await writer.flush();
    assert.equal(calls,0);
    writer.submit({...fixture, chosen:null});
    writer.cancel();
    await writer.flush();
    assert.equal(calls,0);
});
