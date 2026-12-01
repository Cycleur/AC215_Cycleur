import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import { resetAuthSession, sessionFetch } from '../src/lib/auth-session.mjs';

afterEach(() => { mock.restoreAll(); resetAuthSession(); });

test('requests use a refreshed Firebase token and caller cancellation', async () => {
    const controller = new AbortController();
    mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(url, '/api/auth/me');
        assert.equal(options.headers.get('authorization'), 'Bearer current-token');
        assert.equal(options.cache, 'no-store');
        controller.abort();
        assert.equal(options.signal.aborted, true);
        return Response.json({});
    });
    await assert.rejects(sessionFetch({getIdToken: async () => 'current-token'}, '/api/auth/me', {signal: controller.signal}), {name:'AbortError'});
});

test('switching accounts cancels in-flight requests', async () => {
    let signal;
    mock.method(globalThis, 'fetch', async (_, options) => {
        signal = options.signal;
        resetAuthSession();
        return Response.json({uid:'previous-user'});
    });
    await assert.rejects(sessionFetch({getIdToken: async () => 'old-token'}, '/api/auth/me'), {name:'AbortError'});
    assert.equal(signal.aborted, true);
});

test('account changes during token refresh cannot issue an old request', async () => {
    let finish;
    const fetcher = mock.method(globalThis, 'fetch');
    const request = sessionFetch({getIdToken: () => new Promise(resolve => {finish = resolve;})}, '/api/regions');
    resetAuthSession(); finish('old-token');
    await assert.rejects(request, {name:'AbortError'});
    assert.equal(fetcher.mock.callCount(), 0);
});

test('signed-out requests fail before reaching the proxy', async () => {
    const fetcher = mock.method(globalThis, 'fetch');
    await assert.rejects(sessionFetch(null, '/api/regions'), /Sign in/);
    assert.equal(fetcher.mock.callCount(), 0);
});
