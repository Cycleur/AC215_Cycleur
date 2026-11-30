import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sendVerification } from '../src/lib/verification-email.mjs';

test('a verification rate limit does not report that successful registration failed', async () => {
    let calls = 0;
    const user = { uid: 'linked-guest' };
    const send = async () => { calls++; throw Object.assign(new Error(), { code: 'auth/too-many-requests' }); };
    const result = await sendVerification(user, send);
    assert.match(result.notice, /Your account is ready/);
    assert.ok(result.retryAt > Date.now() + 290_000);
    await sendVerification(user, send);
    assert.equal(calls, 1);
});

test('successful sends are cooled down and one user cannot block another', async () => {
    let calls = 0;
    const send = async () => { calls++; };
    assert.match((await sendVerification({ uid: 'first' }, send)).notice, /email sent/);
    await sendVerification({ uid: 'first' }, send);
    await sendVerification({ uid: 'second' }, send);
    assert.equal(calls, 2);
});
