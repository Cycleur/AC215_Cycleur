import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import { GoogleAuth } from 'google-auth-library';
import { apiHeaders, proxyApi, proxyApiDownload, proxyApiStream } from '../src/lib/api-proxy.mjs';
import { readNdjson } from '../src/lib/ndjson.mjs';

afterEach(() => { mock.restoreAll(); delete process.env.API_SERVICE_URL; delete process.env.API_SERVICE_AUDIENCE; });

test('local HTTP skips tokens; HTTPS uses the API base URL as audience', async () => {
    const token = mock.method(GoogleAuth.prototype, 'getIdTokenClient', async (audience) => {
        assert.equal(audience, 'https://api.run.app');
        return { getRequestHeaders: async () => new Headers({ authorization: 'Bearer server-token' }) };
    });
    assert.deepEqual(await apiHeaders('http://localhost:9000'), {});
    assert.equal(token.mock.callCount(), 0);
    process.env.API_SERVICE_URL = 'https://api.run.app/';
    mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(url, 'https://api.run.app/route/plan');
        assert.equal(options.headers['X-Serverless-Authorization'], 'Bearer server-token');
        assert.equal(options.headers.authorization, 'Bearer user-token');
        assert.deepEqual(JSON.parse(options.body), { text: 'shade' });
        return Response.json({ cells: [{ value: null, status: 'mostly_black' }] });
    });
    const request = new Request('http://frontend/api/route/plan', { method: 'POST', body: JSON.stringify({ text: 'shade' }), headers: {authorization:'Bearer user-token'} });
    const response = await proxyApi('/route/plan', request);
    assert.equal((await response.json()).cells[0].value, null);
    assert.equal(response.headers.get('cache-control'), 'no-store');
});

test('forwards backend errors and rejects invalid browser JSON', async () => {
    const fetcher = mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'forbidden' }, { status: 403 }));
    assert.equal((await proxyApi('/regions')).status, 403);
    const request = new Request('http://frontend/api/route/plan', { method: 'POST', body: 'bad json' });
    assert.equal((await proxyApi('/route/plan', request)).status, 400);
    assert.equal(fetcher.mock.callCount(), 1);
});

test('connection failures and timeouts return safe errors', async () => {
    mock.method(globalThis, 'fetch', async () => { throw new Error('private detail'); });
    let response = await proxyApi('/route/plan');
    assert.equal(response.status, 502);
    assert.ok(!(await response.text()).includes('private detail'));
    process.env.API_SERVICE_URL = 'https://api.run.app';
    mock.method(GoogleAuth.prototype, 'getIdTokenClient', async () => { throw new Error('credential detail'); });
    response = await proxyApi('/route/plan');
    assert.equal(response.status, 502);
    assert.ok(!(await response.text()).includes('credential detail'));
    delete process.env.API_SERVICE_URL;
    mock.method(AbortSignal, 'timeout', () => AbortSignal.abort());
    response = await proxyApi('/route/plan');
    assert.equal(response.status, 504);
});

test('streams NDJSON events through without buffering and forwards early errors', async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream({
        start(controller) {
            controller.enqueue(encoder.encode('{"type":"start"}\n{"type":"ce'));
            controller.enqueue(encoder.encode('lls"}\n'));
            controller.close();
        },
    });
    const fetcher = mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(url, 'http://localhost:9000/route/stream');
        assert.deepEqual(JSON.parse(options.body), { text: 'shade' });
        return new Response(stream, { headers: { 'content-type': 'application/x-ndjson' } });
    });
    const request = new Request('http://frontend/api/route/stream', { method: 'POST', body: JSON.stringify({ text: 'shade' }) });
    const response = await proxyApiStream('/route/stream', request);
    assert.equal(response.headers.get('content-type'), 'application/x-ndjson');
    const events = [];
    for await (const event of readNdjson(response.body)) events.push(event.type);
    assert.deepEqual(events, ['start', 'cells']);          // a line split across two chunks is rejoined

    fetcher.mock.restore();
    mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'outside the area' }, { status: 422 }));
    const failed = await proxyApiStream('/route/stream', new Request('http://frontend/x', { method: 'POST', body: '{}' }));
    assert.equal(failed.status, 422);
    assert.equal((await failed.json()).detail, 'outside the area');
    assert.equal((await proxyApiStream('/route/stream', new Request('http://frontend/x', { method: 'POST', body: 'bad' }))).status, 400);
});


test('GET forwards user identity without requiring Cloud Run credentials on HTTP', async () => {
    mock.method(globalThis, 'fetch', async (_, options) => {
        assert.equal(options.method, 'GET');
        assert.equal(options.headers.authorization, 'Bearer guest-token');
        assert.equal(options.headers['X-Serverless-Authorization'], undefined);
        assert.equal(options.body, undefined);
        return Response.json({ uid: 'guest' });
    });
    const response = await proxyApi('/auth/me', new Request('http://frontend/api/auth/me', {headers:{authorization:'Bearer guest-token'}}));
    assert.deepEqual(await response.json(), {uid:'guest'});
});

test('streaming forwards identity and browser cancellation', async () => {
    const abort = new AbortController();
    mock.method(globalThis, 'fetch', async (_, options) => {
        assert.equal(options.headers.authorization, 'Bearer guest-token');
        abort.abort();
        assert.equal(options.signal.aborted, true);
        throw new DOMException('Cancelled', 'AbortError');
    });
    const result = await proxyApiStream('/route/stream', new Request('http://frontend/api/route/stream', {
        method:'POST', body:'{}', headers:{authorization:'Bearer guest-token'}, signal:abort.signal,
    }));
    assert.equal(result.status, 504);
});


test('GKE HTTPS skips IAM; Cloud Run custom domains accept an explicit audience', async () => {
    const token = mock.method(GoogleAuth.prototype, 'getIdTokenClient', async audience => {
        assert.equal(audience, 'https://api.run.app');
        return { getRequestHeaders: async () => new Headers({authorization:'Bearer server-token'}) };
    });
    const request = new Request('http://frontend/api/auth/me', {headers:{authorization:'Bearer user-token'}});
    assert.deepEqual(await apiHeaders('https://api.internal.example', request), {authorization:'Bearer user-token'});
    assert.equal(token.mock.callCount(), 0);
    process.env.API_SERVICE_AUDIENCE = 'https://api.run.app';
    assert.deepEqual(await apiHeaders('https://api.custom.example', request), {
        authorization:'Bearer user-token', 'X-Serverless-Authorization':'Bearer server-token',
    });
});


test('persistence PUT and DELETE retain their HTTP methods and Firebase tokens', async () => {
    const received = [];
    mock.method(globalThis, 'fetch', async (_, options) => {
        received.push(options);
        return Response.json({revision:1});
    });
    for (const method of ['PUT','DELETE']) {
        const request = new Request('http://frontend/api/rides/ride-1', {method,
            headers:{authorization:'Bearer owner-token'}, body:method==='PUT'?'{}':undefined});
        assert.equal((await proxyApi('/rides/ride-1',request)).status,200);
    }
    assert.deepEqual(received.map(r=>r.method),['PUT','DELETE']);
    assert.ok(received.every(r=>r.headers.authorization==='Bearer owner-token'));
    assert.equal(received[1].body,undefined);
});


test('merged GPU handlers forward Firebase status identity and accept a bodyless scheduler tick', async () => {
    const { readFile } = await import('node:fs/promises');
    async function handler(path) {
        const source = (await readFile(new URL('../src/app/api/gpu/' + path, import.meta.url), 'utf8'))
            .replace('@/lib/api-proxy.mjs', new URL('../src/lib/api-proxy.mjs', import.meta.url).href);
        return import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
    }
    const calls = [];
    mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({ url, ...options });
        return Response.json({ on: false });
    });
    const status = await handler('route.js');
    assert.equal((await status.GET(new Request('http://frontend/api/gpu', {
        headers: { authorization: 'Bearer firebase-user-token' },
    }))).status, 200);
    assert.equal(calls[0].headers.authorization, 'Bearer firebase-user-token');
    assert.equal(calls[0].method, 'GET');
    const tick = await handler('tick/route.js');
    assert.equal((await tick.POST(new Request('http://frontend/api/gpu/tick', { method: 'POST' }))).status, 200);
    assert.equal(calls[1].method, 'POST');
    assert.equal(calls[1].url, 'http://localhost:9000/gpu/tick');
    assert.equal(calls[1].headers.authorization, undefined);
});

test('a download passes through with its file name, and an error stays an error', async () => {
    const request = new Request('http://frontend/api/users/me/export', { headers: { authorization: 'Bearer user-token' } });
    const fetcher = mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(url, 'http://localhost:9000/users/me/export');
        assert.equal(options.headers.authorization, 'Bearer user-token');
        return new Response('{"rides": []}', { headers: { 'content-disposition': 'attachment; filename="cycleur-my-data.json"' } });
    });
    const response = await proxyApiDownload('/users/me/export', request);
    assert.deepEqual(await response.json(), { rides: [] });
    assert.match(response.headers.get('content-disposition'), /cycleur-my-data\.json/);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    fetcher.mock.mockImplementation(async () => Response.json({ detail: 'Account deletion has started.' }, { status: 410 }));
    assert.equal((await proxyApiDownload('/users/me/export', request)).status, 410);
    fetcher.mock.mockImplementation(async () => { throw new Error('private detail'); });
    const failed = await proxyApiDownload('/users/me/export', request);
    assert.equal(failed.status, 502);
    assert.ok(!(await failed.text()).includes('private detail'));
});
