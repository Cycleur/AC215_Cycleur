import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { createRideWriter, describeRide } from '../src/lib/ride-persistence.mjs';
const fixture = JSON.parse(readFileSync(new URL('./fixtures/ride.json', import.meta.url), 'utf8').replace(/^\uFEFF/, ''));
const copy = value => JSON.parse(JSON.stringify(value));
const setup = save => createRideWriter({ save, delay: 100000, retryDelay: 100000 });

test('route snapshots keep geometry but never resend server-owned Agent messages', () => {
    const description = describeRide(fixture);
    assert.deepEqual(description.version.data.result.routes[0].geometry, fixture.result.routes[0].geometry);
    assert.equal(description.messages.length, 2);
    assert.ok(description.messages.every(m => m.lane === 'route' && m.version_id === fixture.version_id));
    assert.ok(!description.messages.some(m => m.id === 'answer-1' || m.id === 'question-1'));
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
        assert.ok(calls[1].messages.every(m => m.version_id === 'version-2' && m.lane === 'route'));
        assert.ok(!calls.flatMap(c => c.messages).some(m => m.id === 'answer-1'));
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


test('waiting for persisted context drains generated versions and selection changes before continuing', async () => {
    const calls = [];
    let release;
    const waiting = new Promise(resolve => { release = resolve; });
    const writer = setup(async (_, body) => { calls.push(body); await waiting; return { revision: body.base_revision + 1 }; });
    try {
        writer.submit(fixture);
        let ready = false;
        const persisted = writer.flush().then(() => { ready = true; });
        writer.submit({ ...fixture, chosen: 'preferred', locked: false });
        assert.equal(ready, false);
        release(); await persisted;
        assert.equal(ready, true);
        assert.equal(calls.at(-1).metadata.chosen, 'preferred');
        assert.equal(writer.hasPending(), false);
    } finally { writer.cancel(); }
});

test('a version keeps where it came from only when known, and the notes of messages that changed nothing', () => {
    const plain = describeRide(fixture);
    assert.equal('origin' in plain.version.data, false);
    assert.ok(plain.messages.every(m => !('origin' in m.data)));
    const origin = { kind: 'refine', from: 'v-1', from_route: 'preferred', chain: 'quiet' };
    const messages = [
        ...(fixture.messages || []),
        { id: 'refine-t1-user', turn_id: 't1', role: 'user', text: 'more traffic lights', noted: true },
        { id: 'refine-t1-note', turn_id: 't1', role: 'assistant', text: 'I cannot change traffic lights yet', note: true },
        { id: 'refine-t2-error', turn_id: 't2', role: 'assistant', text: 'failed', error: true, note: true },
    ];
    const described = describeRide({ ...fixture, origin, messages });
    assert.deepEqual(described.version.data.origin, origin);
    assert.deepEqual(described.messages.find(m => m.id === `${fixture.version_id}-result`).data.origin, origin);
    const notes = described.messages.filter(m => m.lane === 'messages');
    assert.deepEqual(notes.map(m => m.id), ['refine-t1-user', 'refine-t1-note']);
    assert.ok(notes.every(m => m.version_id === fixture.version_id && m.data.route_version_id === fixture.version_id));
});
